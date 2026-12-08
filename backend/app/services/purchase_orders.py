"""Purchase order lifecycle.

    draft ──approve──▶ approved ──send──▶ sent ──receive──▶ received
      │                   │
      └──reject──▶ rejected └──cancel──▶ cancelled

Every change uses optimistic locking: the client sends the version it saw, and the UPDATE
only matches if nobody changed the order since. Two planners approving the same draft at
the same moment get one success and one 409 Conflict, never a double approval.
"""

from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import Connection, text

from app.deps import CurrentUser
from app.services import audit

TRANSITIONS: dict[str, dict[str, str]] = {
    # action: {from_status: to_status}
    "approve": {"draft": "approved"},
    "reject": {"draft": "rejected"},
    "send": {"approved": "sent"},
    "cancel": {"approved": "cancelled"},
    "receive": {"sent": "received"},
}

TIMESTAMP_COLUMN = {"approved": "approved_at", "sent": "sent_at", "received": "received_at"}


def list_orders(conn: Connection, status_filter: str | None = None) -> list[dict[str, Any]]:
    rows = conn.execute(
        text(
            """
            SELECT po.id, po.po_number, po.status, po.source, po.created_at, po.updated_at, po.version,
                   s.name AS supplier_name, s.lead_time_days,
                   COUNT(l.id) AS line_count,
                   COALESCE(SUM(l.quantity * l.unit_cost), 0) AS total_value
            FROM purchase_orders po
            JOIN suppliers s ON s.id = po.supplier_id
            LEFT JOIN purchase_order_lines l ON l.purchase_order_id = po.id
            WHERE (CAST(:status AS text) IS NULL OR po.status = :status)
            GROUP BY po.id, s.name, s.lead_time_days
            ORDER BY po.created_at DESC
            """
        ),
        {"status": status_filter},
    ).mappings()
    return [_jsonable(r) for r in rows]


def get_order(conn: Connection, po_id: UUID) -> dict[str, Any]:
    po = (
        conn.execute(
            text(
                """
            SELECT po.*, s.name AS supplier_name, s.lead_time_days,
                   cu.email AS created_by_email, du.email AS decided_by_email
            FROM purchase_orders po
            JOIN suppliers s ON s.id = po.supplier_id
            LEFT JOIN users cu ON cu.id = po.created_by
            LEFT JOIN users du ON du.id = po.decided_by
            WHERE po.id = :id
            """
            ),
            {"id": po_id},
        )
        .mappings()
        .one_or_none()
    )
    if po is None:
        # Also what another tenant's order looks like: RLS hides it, so it does not exist.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Purchase order not found")
    lines = conn.execute(
        text(
            """
            SELECT l.id, l.product_id, p.sku, p.name, l.quantity, l.proposed_quantity, l.unit_cost, p.case_pack, p.moq,
                   l.quantity * l.unit_cost AS line_value
            FROM purchase_order_lines l JOIN products p ON p.id = l.product_id
            WHERE l.purchase_order_id = :id ORDER BY p.sku
            """
        ),
        {"id": po_id},
    ).mappings()
    order = _jsonable(po)
    order["lines"] = [_jsonable(line) for line in lines]
    order["total_value"] = round(sum(line["line_value"] for line in order["lines"]), 2)
    return order


def transition(
    conn: Connection, user: CurrentUser, po_id: UUID, action: str, version: int, note: str | None
) -> dict[str, Any]:
    if action not in TRANSITIONS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown action '{action}'")
    current = get_order(conn, po_id)
    to_status = TRANSITIONS[action].get(current["status"])
    if to_status is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Cannot {action} a purchase order that is {current['status']}")

    ts_col = TIMESTAMP_COLUMN.get(to_status)
    ts_sql = f", {ts_col} = now()" if ts_col else ""
    decided_sql = ", decided_by = :uid, decision_note = :note" if action in ("approve", "reject") else ""
    updated = conn.execute(
        text(
            f"""
            UPDATE purchase_orders
            SET status = :to_status, version = version + 1, updated_at = now() {ts_sql} {decided_sql}
            WHERE id = :id AND version = :version AND status = :from_status
            RETURNING version
            """
        ),
        {
            "to_status": to_status,
            "from_status": current["status"],
            "id": po_id,
            "version": version,
            "uid": user.id,
            "note": note,
        },
    ).one_or_none()
    if updated is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This purchase order was changed by someone else. Reload and try again."
        )

    if to_status == "received":
        # Received goods land in the main warehouse.
        conn.execute(
            text(
                """
                INSERT INTO inventory_levels (tenant_id, product_id, location, on_hand)
                SELECT tenant_id, product_id, 'warehouse', quantity
                FROM purchase_order_lines WHERE purchase_order_id = :id
                ON CONFLICT (product_id, location)
                DO UPDATE SET on_hand = inventory_levels.on_hand + EXCLUDED.on_hand, updated_at = now()
                """
            ),
            {"id": po_id},
        )

    audit.record(
        conn,
        tenant_id=user.tenant_id,
        actor_type="user",
        actor_id=user.id,
        actor_label=user.label,
        action=f"purchase_order.{action}",
        entity_type="purchase_order",
        entity_id=po_id,
        details={"po_number": current["po_number"], "from": current["status"], "to": to_status, "note": note},
    )
    return get_order(conn, po_id)


def update_lines(
    conn: Connection, user: CurrentUser, po_id: UUID, version: int, quantities: dict[UUID, int]
) -> dict[str, Any]:
    current = get_order(conn, po_id)
    if current["status"] != "draft":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only draft purchase orders can be edited")
    line_ids = {UUID(line["id"]) for line in current["lines"]}
    unknown = set(quantities) - line_ids
    if unknown:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Line does not belong to this purchase order")

    bumped = conn.execute(
        text(
            "UPDATE purchase_orders SET version = version + 1, updated_at = now() "
            "WHERE id = :id AND version = :version AND status = 'draft' RETURNING id"
        ),
        {"id": po_id, "version": version},
    ).one_or_none()
    if bumped is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This purchase order was changed by someone else. Reload and try again."
        )

    before = {line["id"]: line["quantity"] for line in current["lines"]}
    changes = {}
    for line_id, qty in quantities.items():
        conn.execute(
            text("UPDATE purchase_order_lines SET quantity = :q WHERE id = :id AND purchase_order_id = :po"),
            {"q": qty, "id": line_id, "po": po_id},
        )
        if before[str(line_id)] != qty:
            changes[str(line_id)] = {"from": before[str(line_id)], "to": qty}

    audit.record(
        conn,
        tenant_id=user.tenant_id,
        actor_type="user",
        actor_id=user.id,
        actor_label=user.label,
        action="purchase_order.edit_lines",
        entity_type="purchase_order",
        entity_id=po_id,
        details={"po_number": current["po_number"], "changes": changes},
    )
    return get_order(conn, po_id)


def _jsonable(row: Any) -> dict[str, Any]:
    out = {}
    for k, v in dict(row).items():
        if isinstance(v, UUID):
            v = str(v)
        elif hasattr(v, "isoformat"):
            v = v.isoformat()
        elif v.__class__.__name__ == "Decimal":
            v = float(v)
        out[k] = v
    return out
