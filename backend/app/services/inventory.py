"""Loads planning data for the current tenant and runs the planning maths over it.

All queries run on a connection whose tenant is already set, so row-level security limits
them to that tenant; none of them filter by tenant_id themselves.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.planning import PlanningInput, PlanningResult, effective_lead_time, plan

HISTORY_DAYS = 120
OPEN_PO_STATUSES = ("approved", "sent")  # stock that is on its way
RECENT_DELIVERIES = 10  # per supplier, for learning its real lead time


@dataclass
class ProductPlan:
    product: dict[str, Any]
    on_hand_by_location: dict[str, int]
    on_order: int
    result: PlanningResult
    planned_lead_time_days: int
    lead_time_std_days: float

    def summary(self) -> dict[str, Any]:
        p, r = self.product, self.result
        return {
            "id": str(p["id"]),
            "sku": p["sku"],
            "name": p["name"],
            "category": p["category"],
            "supplier_id": str(p["supplier_id"]),
            "supplier_name": p["supplier_name"],
            "lead_time_days": p["lead_time_days"],
            "planned_lead_time_days": self.planned_lead_time_days,
            "lead_time_std_days": round(self.lead_time_std_days, 1),
            "unit_cost": float(p["unit_cost"]),
            "case_pack": p["case_pack"],
            "moq": p["moq"],
            "on_hand": sum(self.on_hand_by_location.values()),
            "on_hand_by_location": self.on_hand_by_location,
            "on_order": self.on_order,
            "avg_daily_demand": r.avg_daily_demand,
            "trend_pct": r.trend_pct,
            "safety_stock": r.safety_stock,
            "reorder_point": r.reorder_point,
            "inventory_position": r.inventory_position,
            "days_of_cover": r.days_of_cover,
            "stockout_date": r.stockout_date.isoformat() if r.stockout_date else None,
            "status": r.status.value,
            "recommended_qty": r.recommended_qty,
        }


def today() -> date:
    return date.today()


def load_plans(conn: Connection, product_id: UUID | None = None) -> list[ProductPlan]:
    as_of = today()
    since = as_of - timedelta(days=HISTORY_DAYS)
    params: dict[str, Any] = {"since": since, "as_of": as_of, "pid": product_id}
    only_one = "AND p.id = :pid" if product_id else ""

    products = (
        conn.execute(
            text(
                f"""
            SELECT p.id, p.sku, p.name, p.category, p.supplier_id, p.unit_cost, p.case_pack, p.moq,
                   s.name AS supplier_name, s.lead_time_days
            FROM products p JOIN suppliers s ON s.id = p.supplier_id
            WHERE true {only_one}
            ORDER BY p.sku
            """
            ),
            params,
        )
        .mappings()
        .all()
    )

    sales: dict[UUID, list[float]] = defaultdict(lambda: [0.0] * HISTORY_DAYS)
    for row in conn.execute(
        text(
            f"""
            SELECT product_id, day, SUM(units) AS units FROM sales_daily sd
            WHERE day >= :since AND day < :as_of {only_one.replace("p.id", "sd.product_id")}
            GROUP BY product_id, day
            """
        ),
        params,
    ):
        sales[row.product_id][(row.day - since).days] = float(row.units)

    on_hand: dict[UUID, dict[str, int]] = defaultdict(dict)
    for row in conn.execute(text("SELECT product_id, location, on_hand FROM inventory_levels")):
        on_hand[row.product_id][row.location] = row.on_hand

    on_order: dict[UUID, int] = defaultdict(int)
    for row in conn.execute(
        text(
            """
            SELECT l.product_id, SUM(l.quantity) AS qty
            FROM purchase_order_lines l JOIN purchase_orders po ON po.id = l.purchase_order_id
            WHERE po.status = ANY(:statuses) GROUP BY l.product_id
            """
        ),
        {"statuses": list(OPEN_PO_STATUSES)},
    ):
        on_order[row.product_id] = int(row.qty)

    # How long the supplier really took: sent -> received, for its most recent deliveries.
    delivered: dict[UUID, list[float]] = defaultdict(list)
    for row in conn.execute(
        text(
            """
            SELECT supplier_id, received_at::date - sent_at::date AS days
            FROM purchase_orders
            WHERE status = 'received' AND sent_at IS NOT NULL AND received_at IS NOT NULL
            ORDER BY received_at DESC
            """
        )
    ):
        if len(delivered[row.supplier_id]) < RECENT_DELIVERIES:
            delivered[row.supplier_id].append(float(row.days))

    plans = []
    for p in products:
        locations = on_hand.get(p["id"], {})
        lead, lead_std = effective_lead_time(p["lead_time_days"], delivered[p["supplier_id"]])
        result = plan(
            PlanningInput(
                history=sales[p["id"]],
                as_of=as_of,
                on_hand=sum(locations.values()),
                on_order=on_order[p["id"]],
                lead_time_days=lead,
                case_pack=p["case_pack"],
                moq=p["moq"],
                lead_time_std_days=lead_std,
            )
        )
        plans.append(ProductPlan(dict(p), locations, on_order[p["id"]], result, lead, lead_std))
    return plans


def weekly_sales_by_channel(conn: Connection, product_id: UUID, weeks: int = 16) -> list[dict[str, Any]]:
    as_of = today()
    start = as_of - timedelta(days=weeks * 7)
    rows = conn.execute(
        text(
            """
            SELECT ((day - :start) / 7) AS week, channel, SUM(units) AS units
            FROM sales_daily WHERE product_id = :pid AND day >= :start AND day < :as_of
            GROUP BY 1, 2
            """
        ),
        {"pid": product_id, "start": start, "as_of": as_of},
    )
    out = [
        {"week_start": (start + timedelta(days=7 * w)).isoformat(), "shopify": 0, "amazon": 0, "wholesale": 0}
        for w in range(weeks)
    ]
    for r in rows:
        out[int(r.week)][r.channel] = int(r.units)
    return out


def channel_mix(conn: Connection, product_id: UUID) -> list[dict[str, Any]]:
    """Units per channel, last 28 days vs the 28 before: shows where demand is moving."""
    as_of = today()
    rows = conn.execute(
        text(
            """
            SELECT channel,
                   SUM(units) FILTER (WHERE day >= :d28) AS last_28,
                   SUM(units) FILTER (WHERE day <  :d28) AS prior_28
            FROM sales_daily
            WHERE product_id = :pid AND day >= :d56 AND day < :as_of
            GROUP BY channel ORDER BY channel
            """
        ),
        {"pid": product_id, "as_of": as_of, "d28": as_of - timedelta(days=28), "d56": as_of - timedelta(days=56)},
    )
    mix = []
    for r in rows:
        last, prior = int(r.last_28 or 0), int(r.prior_28 or 0)
        change = round((last - prior) / prior * 100, 1) if prior else None
        mix.append({"channel": r.channel, "last_28_days": last, "prior_28_days": prior, "change_pct": change})
    return mix


def weekly_forecast(result: PlanningResult, weeks: int = 8) -> list[dict[str, Any]]:
    fc = result.forecast[: weeks * 7]
    return [
        {"week_start": fc[i][0].isoformat(), "forecast": round(sum(u for _, u in fc[i : i + 7]))}
        for i in range(0, len(fc), 7)
    ]
