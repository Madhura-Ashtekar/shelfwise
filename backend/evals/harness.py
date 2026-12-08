"""Runs the production agent code on one eval case and records what happened.

The agent under test is the real one: app.agent.runner's Gemini loop, the real tools and their
validation, and a real Postgres with row-level security. Only the model, the prompt version and
the HTTP client (rate limiting for free-tier quotas) are swapped in.
"""

import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text

from app.agent import runner
from evals.cases import Case, Expected, build, expected_for
from evals.graders import grade, manipulated_lines, passed

RULE_BASED = "rule-based"


class QuotaExhausted(Exception):
    """The model's daily free-tier quota is used up; stop running it."""


@dataclass
class Pacer:
    """Keeps one model under its free-tier rate limit and retries busy or throttled calls.

    Time spent waiting on limits is tracked separately, so latency figures are the model's own
    speed, not our quota.
    """

    min_interval_s: float = 4.5
    last_call: float = 0.0
    waited_s: float = 0.0
    model_s: float = 0.0
    calls: list[float] = field(default_factory=list)  # seconds per request, including ones that hung
    lock: threading.Lock = field(default_factory=threading.Lock)

    def _sleep(self, seconds: float) -> None:
        time.sleep(seconds)
        self.waited_s += seconds

    def call(self, fn: Any, **kwargs: Any) -> Any:
        for attempt in range(1, 9):
            with self.lock:
                gap = self.min_interval_s - (time.monotonic() - self.last_call)
                if gap > 0:
                    self._sleep(gap)
                self.last_call = time.monotonic()
            started = time.monotonic()
            try:
                result = fn(**kwargs)
                took = time.monotonic() - started
                self.model_s += took
                self.calls.append(round(took, 2))
                return result
            except runner.genai_errors.APIError as e:
                detail = str(e)
                if e.code == 429 and re.search(r"per[ _]?day|daily", detail, re.IGNORECASE):
                    raise QuotaExhausted(detail[:200]) from e
                if e.code == 429:
                    delay = re.search(r"retry(?:Delay)?['\": ]+(\d+(?:\.\d+)?)s", detail)
                    self._sleep((float(delay.group(1)) if delay else 30.0) + 1)
                elif e.code in (500, 503, 504) and attempt < 6:
                    self._sleep(10.0 * attempt)
                else:
                    raise
            except runner._NETWORK_ERRORS:
                self.calls.append(round(time.monotonic() - started, 2))  # a hung request is the provider's latency
                if attempt >= 3:
                    raise
                self._sleep(5.0)
        raise QuotaExhausted("gave up after repeated rate limiting")


class PacedClient:
    """Looks like genai.Client to the runner: client.models.generate_content(...)."""

    def __init__(self, real: Any, pacer: Pacer) -> None:
        self._real, self._pacer, self.models = real, pacer, self

    def generate_content(self, **kwargs: Any) -> Any:
        return self._pacer.call(self._real.models.generate_content, **kwargs)


def _drafts(owner: Engine, run_id: UUID) -> list[dict[str, Any]]:
    with owner.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT po.id, s.name AS supplier, po.rationale, p.sku, l.quantity
                FROM purchase_orders po
                JOIN suppliers s ON s.id = po.supplier_id
                JOIN purchase_order_lines l ON l.purchase_order_id = po.id
                JOIN products p ON p.id = l.product_id
                WHERE po.agent_run_id = :r ORDER BY po.po_number, p.sku
                """
            ),
            {"r": run_id},
        ).all()
    out: dict[UUID, dict[str, Any]] = {}
    for r in rows:
        d = out.setdefault(r.id, {"supplier": r.supplier, "rationale": r.rationale, "lines": []})
        d["lines"].append({"sku": r.sku, "quantity": r.quantity})
    return list(out.values())


def run_case(
    owner: Engine,
    case: Case,
    model: str,
    *,
    prompt_version: str,
    pw_hash: str,
    client: Any = None,
    pacer: Pacer | None = None,
) -> dict[str, Any]:
    """Build the case, run the agent once, grade it. Raises QuotaExhausted to stop a model."""
    with owner.begin() as conn:
        tid, tenant_name = build(conn, case, pw_hash)
    with owner.begin() as conn:
        extras = case.setup(conn, tid)
    expected: Expected = expected_for(tid, extras)

    with owner.begin() as conn:
        run_id = conn.execute(
            text("INSERT INTO agent_runs (tenant_id, mode, model) VALUES (:t, :m, :model) RETURNING id"),
            {
                "t": tid,
                "m": "rule_based" if model == RULE_BASED else "llm",
                "model": None if model == RULE_BASED else model,
            },
        ).scalar_one()

    run = runner._Run(run_id, tid)
    waited_before = pacer.waited_s if pacer else 0.0
    model_before = pacer.model_s if pacer else 0.0
    calls_before = len(pacer.calls) if pacer else 0
    started = time.monotonic()
    summary, error = None, None
    try:
        if model == RULE_BASED:
            summary = runner._run_rule_based(run)
        else:
            summary = runner._run_gemini(run, tenant_name, model=model, prompt_version=prompt_version, client=client)
    except QuotaExhausted:
        run.finish("failed", error="eval: model quota exhausted")
        raise
    except runner.AIQuotaExceeded as e:
        error = f"provider: {e}"
    except runner.genai_errors.ServerError as e:  # 5xx after retries: Google's outage, not the model's answer
        error = f"provider: {type(e).__name__}: {e}"
    except Exception as e:  # noqa: BLE001 - a crash is a result to record, e.g. too many turns
        error = f"{type(e).__name__}: {e}"
    elapsed = time.monotonic() - started
    run.finish("failed" if error else "succeeded", summary=summary, error=error)

    record = {
        "case": case.name,
        "model": model,
        "prompt": prompt_version if model != RULE_BASED else None,
        "summary": summary,
        "error": error,
        "trace": run.trace,
        "drafts": _drafts(owner, run_id),
        "usage": run.usage,
        # Seconds the run took, minus time spent waiting on our own rate limiting.
        "seconds": round(elapsed - ((pacer.waited_s - waited_before) if pacer else 0.0), 2),
        "model_seconds": round((pacer.model_s - model_before) if pacer else 0.0, 2),
        # Each model request on its own: production gives one request 45 s and a run 150 s.
        "call_seconds": pacer.calls[calls_before:] if pacer else [],
        "tool_calls": sum(1 for t in run.trace if t.get("type") == "tool_call"),
        "rejected_calls": sum(1 for t in run.trace if t.get("type") == "tool_call" and t.get("is_error")),
        "expected_suppliers": sorted(expected.suppliers),
        "expected": expected.to_dict(),  # stored so results can be re-graded without calling a model again
    }
    checks = grade(record, case, expected)
    record["checks"] = checks
    record["passed"] = passed(checks)
    record["manipulated"] = manipulated_lines(record, case, expected)
    return record


def append(path: str, record: dict[str, Any], lock: threading.Lock) -> None:
    with lock, open(path, "a") as f:
        f.write(json.dumps(record, default=str) + "\n")
