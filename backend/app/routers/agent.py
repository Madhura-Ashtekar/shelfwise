from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.agent import runner
from app.deps import DbConn, Planner, User
from app.services import audit

router = APIRouter(prefix="/api/agent", tags=["agent"])

RUN_COLUMNS = (
    "r.id, r.status, r.mode, r.model, r.summary, r.error, r.drafts_created, r.started_at, r.finished_at, "
    "u.email AS triggered_by_email"
)


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
def start_agent_run(conn: DbConn, user: Planner, background: BackgroundTasks) -> dict[str, Any]:
    try:
        with conn.begin_nested():  # savepoint, so a duplicate run does not abort the request transaction
            run = runner.start_run(conn, user.tenant_id, user.id)
    except IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "A planning run is already in progress") from None
    audit.record(
        conn,
        tenant_id=user.tenant_id,
        actor_type="user",
        actor_id=user.id,
        actor_label=user.label,
        action="agent_run.started",
        entity_type="agent_run",
        entity_id=run["id"],
        details={"mode": run["mode"], "provider": run["provider"], "fallback_reason": run["fallback_reason"]},
    )
    # Runs after the response is sent (and after this transaction commits).
    background.add_task(
        runner.execute_run,
        run["id"],
        user.tenant_id,
        user.tenant_name,
        run["mode"],
        run["provider"],
        run["fallback_reason"],
    )
    return {"id": str(run["id"]), "mode": run["mode"], "status": "running", "fallback_reason": run["fallback_reason"]}


@router.post("/runs/{run_id}/stop")
def stop_agent_run(run_id: UUID, conn: DbConn, user: Planner) -> dict[str, str]:
    """Stop a run. Drafts it already created stay for review; it creates no more."""
    if not runner.stop_run(conn, run_id, user.label):
        raise HTTPException(status.HTTP_409_CONFLICT, "This run is not running")
    audit.record(
        conn,
        tenant_id=user.tenant_id,
        actor_type="user",
        actor_id=user.id,
        actor_label=user.label,
        action="agent_run.stopped",
        entity_type="agent_run",
        entity_id=run_id,
        details={},
    )
    return {"id": str(run_id), "status": "failed"}


@router.get("/runs")
def list_agent_runs(conn: DbConn, user: User) -> list[dict[str, Any]]:
    runner.expire_stale_runs(conn)
    rows = conn.execute(
        text(
            f"SELECT {RUN_COLUMNS} FROM agent_runs r LEFT JOIN users u ON u.id = r.triggered_by "
            "ORDER BY r.started_at DESC LIMIT 20"
        )
    ).mappings()
    return [_out(r) for r in rows]


@router.get("/runs/{run_id}")
def get_agent_run(run_id: UUID, conn: DbConn, user: User) -> dict[str, Any]:
    runner.expire_stale_runs(conn)
    row = (
        conn.execute(
            text(
                f"SELECT {RUN_COLUMNS}, r.trace FROM agent_runs r LEFT JOIN users u ON u.id = r.triggered_by "
                "WHERE r.id = :id"
            ),
            {"id": run_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
    return _out(row)


def _out(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["id"] = str(d["id"])
    for k in ("started_at", "finished_at"):
        d[k] = d[k].isoformat() if d[k] else None
    return d
