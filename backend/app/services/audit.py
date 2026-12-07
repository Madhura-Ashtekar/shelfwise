import json
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text


def record(
    conn: Connection,
    *,
    tenant_id: UUID,
    actor_type: str,
    actor_id: UUID | None,
    actor_label: str,
    action: str,
    entity_type: str,
    entity_id: UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Append one audit entry in the caller's transaction (so it commits or rolls back with the change)."""
    conn.execute(
        text(
            """
            INSERT INTO audit_log
                (tenant_id, actor_type, actor_id, actor_label, action, entity_type, entity_id, details)
            VALUES (:tenant_id, :actor_type, :actor_id, :actor_label, :action, :entity_type, :entity_id,
                    CAST(:details AS jsonb))
            """
        ),
        {
            "tenant_id": tenant_id,
            "actor_type": actor_type,
            "actor_id": actor_id,
            "actor_label": actor_label,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "details": json.dumps(details or {}, default=str),
        },
    )
