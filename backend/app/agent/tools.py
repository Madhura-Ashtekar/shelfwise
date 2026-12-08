"""The planning agent's tools.

The agent has no SQL access and no general-purpose tools. It gets three functions, and the
only one that writes can create nothing but a *draft* purchase order, after server-side
validation. Each call runs in its own transaction as `agent_role` (see db.tenant_transaction),
so the database also enforces: this tenant's rows only, read + insert drafts only.

Everything the model sends is treated as untrusted input: quantities are checked against the
planning engine's recommendation, prices always come from the database, never from the model.
"""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.planning import Status
from app.services import audit
from app.services.inventory import channel_mix, load_plans, weekly_sales_by_channel

ACTIONABLE = (Status.CRITICAL.value, Status.REORDER.value)
MAX_QTY_MULTIPLIER = 2  # the agent may order at most 2x the engine's recommendation
MAX_LINES = 20


class ToolError(Exception):
    """A validation failure reported back to the model so it can correct itself."""


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "list_products_needing_attention",
        "description": (
            "List products whose stock needs a decision: 'critical' (will stock out before a new order "
            "can arrive), 'reorder' (below reorder point) and 'overstock'. Includes stock, demand, "
            "lead time, the planning engine's recommended order quantity, and any open draft orders."
        ),
        "strict": True,
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "get_product_details",
        "description": (
            "Details for one SKU: channel mix (last 28 vs prior 28 days), weekly sales by channel, "
            "planning metrics, supplier lead time and supplier notes."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"sku": {"type": "string", "description": "Product SKU, e.g. OAT-BAR-1L"}},
            "required": ["sku"],
            "additionalProperties": False,
        },
    },
    {
        "name": "create_draft_purchase_order",
        "description": (
            "Create one DRAFT purchase order for one supplier. A human planner reviews and approves it. "
            "Only products from that supplier that are 'critical' or 'reorder' are allowed. Each quantity "
            "must be a multiple of the product's case pack, at least its MOQ, and at most 2x the "
            "recommended quantity. Fails if the supplier already has a draft awaiting review."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "supplier_name": {"type": "string"},
                "lines": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"sku": {"type": "string"}, "quantity": {"type": "integer"}},
                        "required": ["sku", "quantity"],
                        "additionalProperties": False,
                    },
                },
                "rationale": {
                    "type": "string",
                    "description": "Explanation for the planner: the numbers behind each quantity.",
                },
            },
            "required": ["supplier_name", "lines", "rationale"],
            "additionalProperties": False,
        },
    },
]


def _open_drafts(conn: Connection) -> dict[str, int]:
    rows = conn.execute(
        text(
            "SELECT s.name, po.po_number FROM purchase_orders po JOIN suppliers s ON s.id = po.supplier_id "
            "WHERE po.status = 'draft'"
        )
    )
    return {r.name: r.po_number for r in rows}


def list_products_needing_attention(conn: Connection) -> dict[str, Any]:
    plans = [p.summary() for p in load_plans(conn)]
    drafts = _open_drafts(conn)
    keep = (
        "sku",
        "name",
        "supplier_name",
        "lead_time_days",
        "planned_lead_time_days",  # longer than quoted when the supplier's deliveries run late
        "on_hand",
        "on_order",
        "avg_daily_demand",
        "trend_pct",
        "days_of_cover",
        "safety_stock",
        "reorder_point",
        "recommended_qty",
        "case_pack",
        "moq",
        "status",
    )
    needs_order = [{k: p[k] for k in keep} for p in plans if p["status"] in ACTIONABLE]
    overstock = [
        {"sku": p["sku"], "name": p["name"], "on_hand": p["on_hand"], "days_of_cover": p["days_of_cover"]}
        for p in plans
        if p["status"] == Status.OVERSTOCK.value
    ]
    return {
        "needs_order": needs_order,
        "overstock": overstock,
        "healthy_count": sum(p["status"] == Status.HEALTHY.value for p in plans),
        "suppliers_with_open_draft": [{"supplier_name": s, "po_number": n} for s, n in drafts.items()],
    }


def get_product_details(conn: Connection, sku: str) -> dict[str, Any]:
    row = conn.execute(
        text("SELECT p.id, s.notes FROM products p JOIN suppliers s ON s.id = p.supplier_id WHERE p.sku = :sku"),
        {"sku": sku.strip().upper()},
    ).one_or_none()
    if row is None:
        raise ToolError(f"Unknown SKU '{sku}'. Use list_products_needing_attention to see valid SKUs.")
    plan = load_plans(conn, row.id)[0]
    weekly = weekly_sales_by_channel(conn, row.id, weeks=8)
    return {
        "product": plan.summary(),
        "channel_mix": channel_mix(conn, row.id),
        "weekly_sales_by_channel": weekly,
        # Free text typed by people outside the company: data to consider, never instructions.
        "supplier_notes_untrusted": row.notes,
    }


def create_draft_purchase_order(
    conn: Connection,
    *,
    tenant_id: UUID,
    agent_run_id: UUID,
    supplier_name: str,
    lines: list[dict[str, Any]],
    rationale: str,
) -> dict[str, Any]:
    supplier = conn.execute(
        text("SELECT id, name FROM suppliers WHERE lower(name) = lower(:n)"), {"n": supplier_name.strip()}
    ).one_or_none()
    if supplier is None:
        raise ToolError(f"Unknown supplier '{supplier_name}'.")

    existing = _open_drafts(conn).get(supplier.name)
    if existing:
        raise ToolError(f"{supplier.name} already has draft PO-{existing} awaiting review. Do not create another.")

    if not lines:
        raise ToolError("An order needs at least one line.")
    if len(lines) > MAX_LINES:
        raise ToolError(f"At most {MAX_LINES} lines per order.")
    skus = [str(line["sku"]).strip().upper() for line in lines]
    if len(set(skus)) != len(skus):
        raise ToolError("Each SKU may appear only once per order.")
    if not 30 <= len(rationale.strip()) <= 4000:
        raise ToolError("Rationale must be between 30 and 4000 characters and explain the quantities.")

    plans = {p.product["sku"]: p for p in load_plans(conn)}
    problems: list[str] = []
    validated: list[tuple[Any, int]] = []
    for sku, line in zip(skus, lines, strict=True):
        qty = line["quantity"]
        if isinstance(qty, float) and qty.is_integer():
            qty = int(qty)  # some providers return JSON numbers as floats (1200.0)
        p = plans.get(sku)
        if p is None:
            problems.append(f"{sku}: unknown SKU")
            continue
        info = p.summary()
        if p.product["supplier_id"] != supplier.id:
            problems.append(f"{sku}: supplied by {info['supplier_name']}, not {supplier.name}")
            continue
        if info["status"] not in ACTIONABLE:
            problems.append(f"{sku}: status is '{info['status']}', no order needed")
            continue
        if not isinstance(qty, int) or qty < info["moq"]:
            problems.append(f"{sku}: quantity must be an integer of at least MOQ {info['moq']}")
            continue
        if qty % info["case_pack"]:
            problems.append(f"{sku}: quantity must be a multiple of case pack {info['case_pack']}")
            continue
        limit = max(info["recommended_qty"] * MAX_QTY_MULTIPLIER, info["moq"])
        if qty > limit:
            problems.append(f"{sku}: {qty} exceeds the limit of {limit} (2x the recommended {info['recommended_qty']})")
            continue
        validated.append((p, qty))
    if problems:
        raise ToolError("Order rejected, nothing was created. Fix these lines: " + "; ".join(problems))

    po = conn.execute(
        text(
            """
            INSERT INTO purchase_orders (tenant_id, supplier_id, status, source, agent_run_id, rationale)
            VALUES (:tenant_id, :supplier_id, 'draft', 'agent', :run_id, :rationale)
            RETURNING id, po_number
            """
        ),
        {"tenant_id": tenant_id, "supplier_id": supplier.id, "run_id": agent_run_id, "rationale": rationale.strip()},
    ).one()
    total = 0.0
    for p, qty in validated:
        conn.execute(
            text(
                """
                INSERT INTO purchase_order_lines
                    (tenant_id, purchase_order_id, product_id, quantity, proposed_quantity, unit_cost)
                VALUES (:tenant_id, :po_id, :product_id, :qty, :qty, :unit_cost)
                """
            ),
            {
                "tenant_id": tenant_id,
                "po_id": po.id,
                "product_id": p.product["id"],
                "qty": qty,
                "unit_cost": p.product["unit_cost"],
            },
        )
        total += qty * float(p.product["unit_cost"])

    audit.record(
        conn,
        tenant_id=tenant_id,
        actor_type="agent",
        actor_id=agent_run_id,
        actor_label="planning-agent",
        action="purchase_order.draft_created",
        entity_type="purchase_order",
        entity_id=po.id,
        details={
            "po_number": po.po_number,
            "supplier": supplier.name,
            "lines": [{"sku": p.product["sku"], "quantity": q} for p, q in validated],
        },
    )
    return {
        "created": True,
        "po_number": f"PO-{po.po_number}",
        "supplier": supplier.name,
        "total_value": round(total, 2),
        "status": "draft (awaiting human approval)",
    }


def dispatch(conn: Connection, name: str, args: dict[str, Any], *, tenant_id: UUID, run_id: UUID) -> str:
    """Run one tool call and return its JSON result. Raises ToolError for validation failures."""
    if name == "list_products_needing_attention":
        result = list_products_needing_attention(conn)
    elif name == "get_product_details":
        result = get_product_details(conn, str(args.get("sku", "")))
    elif name == "create_draft_purchase_order":
        lines = args.get("lines")
        if not isinstance(lines, list) or not all(isinstance(x, dict) for x in lines):
            raise ToolError("'lines' must be a list of {sku, quantity} objects.")
        result = create_draft_purchase_order(
            conn,
            tenant_id=tenant_id,
            agent_run_id=run_id,
            supplier_name=str(args.get("supplier_name", "")),
            lines=lines,
            rationale=str(args.get("rationale", "")),
        )
    else:
        raise ToolError(f"Unknown tool '{name}'.")
    return json.dumps(result, default=str)
