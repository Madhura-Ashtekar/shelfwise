from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import text

from app.deps import DbConn, User
from app.planning import Status
from app.services import purchase_orders
from app.services.inventory import channel_mix, load_plans, weekly_forecast, weekly_sales_by_channel

router = APIRouter(prefix="/api", tags=["planning"])

STATUS_ORDER = {Status.CRITICAL: 0, Status.REORDER: 1, Status.OVERSTOCK: 2, Status.HEALTHY: 3}


@router.get("/dashboard")
def dashboard(conn: DbConn, user: User) -> dict[str, Any]:
    plans = load_plans(conn)
    plans.sort(key=lambda p: (STATUS_ORDER[p.result.status], p.result.days_of_cover or 10**6))
    counts = {s.value: 0 for s in Status}
    inventory_value = 0.0
    for p in plans:
        counts[p.result.status.value] += 1
        inventory_value += sum(p.on_hand_by_location.values()) * float(p.product["unit_cost"])

    drafts = purchase_orders.list_orders(conn, "draft")
    open_value = conn.execute(
        text(
            "SELECT COALESCE(SUM(l.quantity * l.unit_cost), 0) FROM purchase_order_lines l "
            "JOIN purchase_orders po ON po.id = l.purchase_order_id WHERE po.status IN ('approved', 'sent')"
        )
    ).scalar_one()
    return {
        "status_counts": counts,
        "inventory_value": round(inventory_value, 2),
        "open_po_value": float(open_value),
        "drafts_awaiting_review": len(drafts),
        "products": [p.summary() for p in plans],
    }


@router.get("/products/{product_id}")
def product_detail(product_id: UUID, conn: DbConn, user: User) -> dict[str, Any]:
    plans = load_plans(conn, product_id)
    if not plans:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    p = plans[0]
    open_orders = conn.execute(
        text(
            """
            SELECT po.id, po.po_number, po.status, l.quantity
            FROM purchase_order_lines l JOIN purchase_orders po ON po.id = l.purchase_order_id
            WHERE l.product_id = :pid AND po.status IN ('draft', 'approved', 'sent')
            ORDER BY po.created_at DESC
            """
        ),
        {"pid": product_id},
    ).mappings()
    return {
        "product": p.summary(),
        "weekly_sales": weekly_sales_by_channel(conn, product_id),
        "weekly_forecast": weekly_forecast(p.result),
        "channel_mix": channel_mix(conn, product_id),
        "open_orders": [{**dict(o), "id": str(o["id"])} for o in open_orders],
    }
