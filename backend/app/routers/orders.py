from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter

from app.deps import DbConn, Planner, User
from app.schemas import TransitionRequest, UpdateLinesRequest
from app.services import purchase_orders

router = APIRouter(prefix="/api/purchase-orders", tags=["purchase orders"])

StatusFilter = Literal["draft", "approved", "rejected", "sent", "received", "cancelled"]


@router.get("")
def list_purchase_orders(conn: DbConn, user: User, status: StatusFilter | None = None) -> list[dict[str, Any]]:
    return purchase_orders.list_orders(conn, status)


@router.get("/{po_id}")
def get_purchase_order(po_id: UUID, conn: DbConn, user: User) -> dict[str, Any]:
    return purchase_orders.get_order(conn, po_id)


@router.post("/{po_id}/transition")
def transition_purchase_order(po_id: UUID, body: TransitionRequest, conn: DbConn, user: Planner) -> dict[str, Any]:
    return purchase_orders.transition(conn, user, po_id, body.action, body.version, body.note)


@router.patch("/{po_id}/lines")
def update_purchase_order_lines(po_id: UUID, body: UpdateLinesRequest, conn: DbConn, user: Planner) -> dict[str, Any]:
    quantities = {line.line_id: line.quantity for line in body.lines}
    return purchase_orders.update_lines(conn, user, po_id, body.version, quantities)
