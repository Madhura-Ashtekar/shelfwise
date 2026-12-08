"""Production feedback on the planning agent, rolled up per run and per version.

The eval suite measures the agent before a change ships; this measures it after. Every run
records its model and prompt version, so what planners did with its drafts (approved as
proposed, approved after editing quantities, rejected) and how they rated it can be compared
across versions, next to the offline eval score of the same version.
"""

import json
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.agent.pricing import run_cost_usd

APPROVED = ("approved", "sent", "received", "cancelled")  # a planner approved it at some point
# Offline eval results per "model · prompt", written by `python -m evals.report --scores`.
EVAL_SCORES = Path(__file__).resolve().parent.parent / "agent" / "eval_scores.json"


def version_key(mode: str, model: str | None, prompt_version: str | None) -> str:
    if mode == "rule_based":
        return "rule-based"
    return f"{model or 'unknown model'} · {prompt_version or 'unrecorded'}"


def draft_outcomes(conn: Connection, run_ids: list[UUID] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Agent drafts per run, each with its status and the lines' proposed vs current quantities."""
    rows = conn.execute(
        text(
            """
            SELECT po.agent_run_id, po.id, po.po_number, po.status, po.decision_note, s.name AS supplier_name,
                   p.sku, l.quantity, COALESCE(l.proposed_quantity, l.quantity) AS proposed
            FROM purchase_orders po
            JOIN suppliers s ON s.id = po.supplier_id
            JOIN purchase_order_lines l ON l.purchase_order_id = po.id
            JOIN products p ON p.id = l.product_id
            WHERE po.source = 'agent' AND (CAST(:ids AS uuid[]) IS NULL OR po.agent_run_id = ANY(:ids))
            ORDER BY po.po_number, p.sku
            """
        ),
        {"ids": run_ids},
    )
    drafts: dict[str, dict[str, Any]] = {}
    for r in rows:
        d = drafts.setdefault(
            str(r.id),
            {
                "run_id": str(r.agent_run_id),
                "id": str(r.id),
                "po_number": r.po_number,
                "supplier_name": r.supplier_name,
                "status": r.status,
                "decision_note": r.decision_note,
                "lines": [],
            },
        )
        d["lines"].append({"sku": r.sku, "proposed": r.proposed, "final": r.quantity})
    by_run: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in drafts.values():
        d["edited"] = any(line["proposed"] != line["final"] for line in d["lines"])
        d["outcome"] = _outcome(d)
        by_run[d["run_id"]].append(d)
    return by_run


def _outcome(draft: dict[str, Any]) -> str:
    if draft["status"] == "draft":
        return "pending"
    if draft["status"] == "rejected":
        return "rejected"
    return "edited" if draft["edited"] else "accepted"


def feedback_for(conn: Connection, run_ids: list[UUID] | None = None) -> dict[str, list[dict[str, Any]]]:
    rows = conn.execute(
        text(
            """
            SELECT f.run_id, f.user_id, u.email, f.rating, f.reasons, f.comment, f.updated_at
            FROM agent_run_feedback f JOIN users u ON u.id = f.user_id
            WHERE CAST(:ids AS uuid[]) IS NULL OR f.run_id = ANY(:ids)
            ORDER BY f.updated_at DESC
            """
        ),
        {"ids": run_ids},
    )
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        out[str(r.run_id)].append(
            {
                "user_id": str(r.user_id),
                "user_email": r.email,
                "rating": r.rating,
                "reasons": list(r.reasons),
                "comment": r.comment,
                "updated_at": r.updated_at.isoformat(),
            }
        )
    return out


def save_feedback(
    conn: Connection, tenant_id: UUID, run_id: UUID, user_id: UUID, rating: str, reasons: list[str], comment: str
) -> None:
    conn.execute(
        text(
            """
            INSERT INTO agent_run_feedback (tenant_id, run_id, user_id, rating, reasons, comment)
            VALUES (:t, :r, :u, :rating, :reasons, :comment)
            ON CONFLICT (run_id, user_id) DO UPDATE
            SET rating = EXCLUDED.rating, reasons = EXCLUDED.reasons, comment = EXCLUDED.comment, updated_at = now()
            """
        ),
        {"t": tenant_id, "r": run_id, "u": user_id, "rating": rating, "reasons": reasons, "comment": comment},
    )


def run_row(run: dict[str, Any], drafts: list[dict[str, Any]], feedback: list[dict[str, Any]]) -> dict[str, Any]:
    """A run as the history table shows it: version, cost, what happened to its drafts, its ratings."""
    started, finished = run["started_at"], run["finished_at"]
    counts = {k: sum(d["outcome"] == k for d in drafts) for k in ("accepted", "edited", "rejected", "pending")}
    return {
        "id": str(run["id"]),
        "started_at": started.isoformat(),
        "triggered_by_email": run["triggered_by_email"],
        "status": run["status"],
        "mode": run["mode"],
        "model": run["model"],
        "prompt_version": run["prompt_version"],
        "version": version_key(run["mode"], run["model"], run["prompt_version"]),
        "seconds": round((finished - started).total_seconds(), 1) if finished else None,
        "llm_calls": run["llm_calls"],
        "input_tokens": run["input_tokens"],
        "output_tokens": run["output_tokens"] + run["thinking_tokens"],
        "cost_usd": run_cost_usd(
            run["model"] if run["mode"] == "llm" else None,
            run["input_tokens"],
            run["output_tokens"] + run["thinking_tokens"],
            started.date(),
        ),
        "drafts": len(drafts),
        "outcomes": counts,
        "thumbs_up": sum(f["rating"] == "up" for f in feedback),
        "thumbs_down": sum(f["rating"] == "down" for f in feedback),
    }


def _share(n: int, total: int) -> float | None:
    return round(n / total, 3) if total else None


def version_summary(rows: list[dict[str, Any]], draft_lines: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Per model and prompt version: reliability, speed, cost, planner decisions and ratings."""
    scores = _eval_scores()
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        groups[r["version"]].append(r)
    out = []
    for version, runs in groups.items():
        decided = sum(r["outcomes"]["accepted"] + r["outcomes"]["edited"] + r["outcomes"]["rejected"] for r in runs)
        accepted = sum(r["outcomes"]["accepted"] for r in runs)
        edited = sum(r["outcomes"]["edited"] for r in runs)
        rejected = sum(r["outcomes"]["rejected"] for r in runs)
        # How far planners moved the agent's quantities, over lines of approved drafts.
        changes = [
            abs(line["final"] - line["proposed"]) / line["proposed"]
            for r in runs
            for d in draft_lines.get(r["id"], [])
            if d["outcome"] in ("accepted", "edited")
            for line in d["lines"]
        ]
        seconds = [r["seconds"] for r in runs if r["seconds"] is not None and r["status"] == "succeeded"]
        costs = [r["cost_usd"] for r in runs if r["cost_usd"] is not None]
        rated = sum(r["thumbs_up"] + r["thumbs_down"] for r in runs)
        out.append(
            {
                "version": version,
                "mode": runs[0]["mode"],
                "model": runs[0]["model"],
                "prompt_version": runs[0]["prompt_version"],
                "runs": len(runs),
                "failed": sum(r["status"] == "failed" for r in runs),
                "first_run": min(r["started_at"] for r in runs),
                "last_run": max(r["started_at"] for r in runs),
                "median_seconds": round(statistics.median(seconds), 1) if seconds else None,
                "avg_cost_usd": statistics.fmean(costs) if costs else None,
                "drafts": sum(r["drafts"] for r in runs),
                "decided": decided,
                "accepted_share": _share(accepted, decided),
                "edited_share": _share(edited, decided),
                "rejected_share": _share(rejected, decided),
                "avg_quantity_change": round(statistics.fmean(changes), 3) if changes else None,
                "thumbs_up": sum(r["thumbs_up"] for r in runs),
                "thumbs_down": sum(r["thumbs_down"] for r in runs),
                "approval_rating": _share(sum(r["thumbs_up"] for r in runs), rated),
                "eval": scores.get(version),
            }
        )
    out.sort(key=lambda v: v["last_run"], reverse=True)
    return out


def _eval_scores() -> dict[str, Any]:
    try:
        return json.loads(EVAL_SCORES.read_text())
    except (OSError, ValueError):
        return {}
