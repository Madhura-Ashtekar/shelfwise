from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import text

from app.deps import Admin, DbConn

router = APIRouter(prefix="/api/audit-log", tags=["audit"])


@router.get("")
def list_audit_log(conn: DbConn, user: Admin, limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
    rows = conn.execute(
        text(
            "SELECT id, actor_type, actor_label, action, entity_type, entity_id, details, created_at "
            "FROM audit_log ORDER BY created_at DESC LIMIT :limit"
        ),
        {"limit": limit},
    ).mappings()
    return [
        {
            **dict(r),
            "id": str(r["id"]),
            "entity_id": str(r["entity_id"]) if r["entity_id"] else None,
            "created_at": r["created_at"].isoformat(),
        }
        for r in rows
    ]
