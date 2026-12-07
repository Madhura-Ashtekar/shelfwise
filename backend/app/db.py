"""Database access.

Every request runs in one transaction. Once the caller is authenticated we set
`app.tenant_id` with set_config(..., is_local => true), so the value disappears at
COMMIT/ROLLBACK and can never leak to the next request that reuses the pooled connection.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import Connection, create_engine, text

from app.config import get_settings

engine = create_engine(get_settings().database_url, pool_pre_ping=True, pool_size=10)


def get_conn() -> Iterator[Connection]:
    """FastAPI dependency: one transaction per request, rolled back on any exception."""
    with engine.begin() as conn:
        yield conn


def set_tenant(conn: Connection, tenant_id: UUID) -> None:
    conn.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_id)})


@contextmanager
def tenant_transaction(tenant_id: UUID, *, as_agent: bool = False) -> Iterator[Connection]:
    """A standalone transaction scoped to one tenant (used by background agent runs).

    With as_agent=True the transaction also drops to the narrower `agent_role`, so the
    database itself limits what agent tool calls can touch.
    """
    with engine.begin() as conn:
        set_tenant(conn, tenant_id)
        if as_agent:
            conn.execute(text("SET LOCAL ROLE agent_role"))
        yield conn
