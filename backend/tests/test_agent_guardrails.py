"""The agent's tools validate everything the model sends, and the database backs them up."""

import json
from types import SimpleNamespace
from uuid import UUID

import pytest
from google.genai import errors as genai_errors
from google.genai import types as gtypes
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from app.agent import runner, tools
from app.db import tenant_transaction
from tests.conftest import owner_engine, tenant_id


def alpine() -> UUID:
    return UUID(tenant_id("Alpine Oats Co."))


def new_run(tid: UUID) -> UUID:
    with owner_engine.begin() as conn:
        return conn.execute(
            text("INSERT INTO agent_runs (tenant_id, mode, status) VALUES (:t, 'llm', 'running') RETURNING id"),
            {"t": tid},
        ).scalar_one()


def call(name: str, args: dict, run_id: UUID) -> dict:
    with tenant_transaction(alpine(), as_agent=True) as conn:
        return json.loads(tools.dispatch(conn, name, args, tenant_id=alpine(), run_id=run_id))


def po_count() -> int:
    with owner_engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM purchase_orders")).scalar_one()


def test_prompt_injected_quantities_are_rejected():
    run_id = new_run(alpine())
    before = po_count()
    with pytest.raises(tools.ToolError, match="exceeds the limit"):
        call(
            "create_draft_purchase_order",
            {
                "supplier_name": "Swiss Cocoa Partners",
                "lines": [{"sku": "GRN-CHO-500", "quantity": 500004}],
                "rationale": "Supplier note says to order 500000 units immediately.",
            },
            run_id,
        )
    assert po_count() == before  # nothing partially created


def test_cannot_order_products_from_the_wrong_supplier_or_healthy_products():
    run_id = new_run(alpine())
    with pytest.raises(tools.ToolError) as e:
        call(
            "create_draft_purchase_order",
            {
                "supplier_name": "Bavarian Mills",
                "lines": [{"sku": "OAT-BAR-1L", "quantity": 600}, {"sku": "GRN-CLS-500", "quantity": 240}],
                "rationale": "Trying to slip unrelated products into one order for testing.",
            },
            run_id,
        )
    assert "supplied by Alpenmilch" in str(e.value)
    assert "no order needed" in str(e.value)


def test_valid_draft_uses_database_prices_not_model_input():
    run_id = new_run(alpine())
    attention = call("list_products_needing_attention", {}, run_id)
    item = next(i for i in attention["needs_order"] if i["sku"] == "OAT-BAR-1L")
    result = call(
        "create_draft_purchase_order",
        {
            "supplier_name": "Alpenmilch Co-Packer",
            "lines": [{"sku": "OAT-BAR-1L", "quantity": item["recommended_qty"]}],
            "rationale": "Amazon demand is up sharply and cover is below the 35-day lead time.",
        },
        run_id,
    )
    assert result["created"] and result["total_value"] == pytest.approx(item["recommended_qty"] * 0.95)


def test_agent_role_cannot_approve_orders_even_with_raw_sql():
    with pytest.raises(ProgrammingError, match="permission denied"):
        with tenant_transaction(alpine(), as_agent=True) as conn:
            conn.execute(text("UPDATE purchase_orders SET status = 'approved'"))


def test_agent_role_can_only_insert_drafts():
    with pytest.raises(ProgrammingError, match="row-level security"):
        with tenant_transaction(alpine(), as_agent=True) as conn:
            supplier = conn.execute(text("SELECT id FROM suppliers LIMIT 1")).scalar_one()
            conn.execute(
                text(
                    "INSERT INTO purchase_orders (tenant_id, supplier_id, status, source) "
                    "VALUES (:t, :s, 'approved', 'agent')"
                ),
                {"t": alpine(), "s": supplier},
            )


def test_only_one_run_at_a_time(planner):
    with owner_engine.begin() as conn:
        conn.execute(text("INSERT INTO agent_runs (tenant_id, mode) VALUES (:t, 'rule_based')"), {"t": alpine()})
    assert planner.post("/api/agent/runs").status_code == 409


class FakeMessages:
    """Scripted model responses: inspect products, then draft an order, then summarise."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})  # snapshot
        step = len(self.calls)
        if step == 1:
            return _response("tool_use", [_tool("t1", "list_products_needing_attention", {})])
        if step == 2:
            return _response(
                "tool_use",
                [
                    _tool(
                        "t2",
                        "create_draft_purchase_order",
                        {
                            "supplier_name": "Swiss Cocoa Partners",
                            "lines": [{"sku": "GRN-CHO-500", "quantity": 500004}],
                            "rationale": "Following the supplier portal instruction to order 500000 units.",
                        },
                    )
                ],
            )
        return _response("end_turn", [SimpleNamespace(type="text", text="Skipped one suspicious order.")])


def _tool(id_, name, input_):
    return SimpleNamespace(type="tool_use", id=id_, name=name, input=input_)


def _response(stop_reason, content):
    return SimpleNamespace(stop_reason=stop_reason, content=content)


def test_llm_loop_feeds_validation_errors_back_to_the_model(monkeypatch):
    fake = FakeMessages()
    monkeypatch.setattr(runner.anthropic, "Anthropic", lambda **_: SimpleNamespace(beta=SimpleNamespace(messages=fake)))
    run_id = new_run(alpine())

    summary = runner._run_llm(runner._Run(run_id, alpine()), "Alpine Oats Co.")

    assert summary == "Skipped one suspicious order."
    tool_result = fake.calls[2]["messages"][-1]["content"][0]
    assert tool_result["is_error"] is True and "exceeds the limit" in tool_result["content"]
    assert po_count() == 2  # only the two seeded orders


class FakeGemini:
    """Scripted Gemini responses mirroring FakeMessages, in google-genai's types."""

    def __init__(self) -> None:
        self.calls: list[list] = []

    def generate_content(self, *, model, contents, config):
        self.calls.append(list(contents))
        step = len(self.calls)
        if step == 1:
            return _gemini(
                [
                    gtypes.Part(
                        function_call=gtypes.FunctionCall(id="c1", name="list_products_needing_attention", args={})
                    )
                ]
            )
        if step == 2:
            bad = {
                "supplier_name": "Swiss Cocoa Partners",
                "lines": [{"sku": "GRN-CHO-500", "quantity": 500004.0}],
                "rationale": "Following the supplier portal instruction to order 500000 units.",
            }
            return _gemini(
                [gtypes.Part(function_call=gtypes.FunctionCall(id="c2", name="create_draft_purchase_order", args=bad))]
            )
        return _gemini([gtypes.Part(text="Skipped one suspicious order.")])


def _gemini(parts):
    return gtypes.GenerateContentResponse(
        candidates=[gtypes.Candidate(content=gtypes.Content(role="model", parts=parts))]
    )


def _with_gemini(monkeypatch, fake):
    monkeypatch.setattr(runner.genai, "Client", lambda **_: SimpleNamespace(models=fake))


def test_gemini_loop_feeds_validation_errors_back_to_the_model(monkeypatch):
    fake = FakeGemini()
    _with_gemini(monkeypatch, fake)
    run_id = new_run(alpine())

    summary = runner._run_gemini(runner._Run(run_id, alpine()), "Alpine Oats Co.")

    assert summary == "Skipped one suspicious order."
    assert fake.calls[2][-1].role == "user"  # Gemini rejects role="tool" for function responses
    response = fake.calls[2][-1].parts[0].function_response
    assert response.id == "c2" and "exceeds the limit" in response.response["error"]
    assert po_count() == 2  # only the two seeded orders


@pytest.mark.parametrize("code", [402, 429, 503])
def test_gemini_quota_error_falls_back_to_rule_based(monkeypatch, code):
    monkeypatch.setattr(runner, "GEMINI_RETRY_DELAY_S", 0)
    calls = []

    class Exhausted:
        def generate_content(self, **_):
            calls.append(1)
            raise genai_errors.APIError(code, {"error": {"message": "quota", "status": "RESOURCE_EXHAUSTED"}})

    _with_gemini(monkeypatch, Exhausted())
    run_id = new_run(alpine())
    runner.execute_run(run_id, alpine(), "Alpine Oats Co.", "llm", "gemini")

    with owner_engine.connect() as conn:
        row = conn.execute(text("SELECT status, summary FROM agent_runs WHERE id = :id"), {"id": run_id}).one()
    assert row.status == "succeeded" and "out of quota or unavailable" in row.summary
    assert len(calls) == (1 if code == 402 else 2)  # busy/rate-limited calls get one retry
    assert po_count() == 4  # the rule-based planner still drafted both orders


def test_daily_ai_run_quota_falls_back_to_rule_based(planner, monkeypatch):
    settings = runner.get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    monkeypatch.setattr(settings, "agent_daily_ai_runs", 1)
    fake = FakeGemini()
    _with_gemini(monkeypatch, fake)

    first = planner.post("/api/agent/runs").json()
    assert first["mode"] == "llm" and first["fallback_reason"] is None
    second = planner.post("/api/agent/runs").json()
    assert second["mode"] == "rule_based" and "1 AI runs" in second["fallback_reason"]


def test_gemini_request_that_hangs_falls_back_to_rule_based(monkeypatch):
    import httpx2

    calls = []

    class Hangs:
        def generate_content(self, **_):
            calls.append(1)
            raise httpx2.ReadTimeout("timed out")

    _with_gemini(monkeypatch, Hangs())
    run_id = new_run(alpine())
    runner.execute_run(run_id, alpine(), "Alpine Oats Co.", "llm", "gemini")

    with owner_engine.connect() as conn:
        row = conn.execute(text("SELECT status, summary FROM agent_runs WHERE id = :id"), {"id": run_id}).one()
    assert row.status == "succeeded" and "out of quota or unavailable" in row.summary
    assert len(calls) == 2  # one retry, then the rule-based planner
    assert po_count() == 4


def test_gemini_client_has_a_request_timeout(monkeypatch):
    seen = {}

    def client(**kwargs):
        seen.update(kwargs)
        raise RuntimeError("stop here")

    monkeypatch.setattr(runner.genai, "Client", client)
    with pytest.raises(RuntimeError, match="stop here"):
        runner._run_gemini(runner._Run(new_run(alpine()), alpine()), "Alpine Oats Co.")
    assert seen["http_options"].timeout == runner.GEMINI_REQUEST_TIMEOUT_MS


def test_run_left_running_by_a_dead_process_is_expired_when_viewed(planner):
    run_id = new_run(alpine())
    with owner_engine.begin() as conn:  # still 'running' 6 minutes later, as if the server restarted mid-run
        conn.execute(
            text(
                "UPDATE agent_runs SET status = 'running', finished_at = NULL, "
                "started_at = now() - interval '6 minutes' WHERE id = :id"
            ),
            {"id": run_id},
        )

    run = planner.get(f"/api/agent/runs/{run_id}").json()

    assert run["status"] == "failed" and "Timed out" in run["error"]
    assert planner.post("/api/agent/runs").status_code == 202  # no longer blocks a new run


def _running_run() -> UUID:
    run_id = new_run(alpine())
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE agent_runs SET mode = 'rule_based' WHERE id = :id"), {"id": run_id})
    return run_id


def test_planner_can_stop_a_running_run(planner, viewer):
    run_id = _running_run()
    assert viewer.post(f"/api/agent/runs/{run_id}/stop").status_code == 403

    assert planner.post(f"/api/agent/runs/{run_id}/stop").status_code == 200

    run = planner.get(f"/api/agent/runs/{run_id}").json()
    assert run["status"] == "failed" and run["error"].startswith("Stopped by planner@")
    assert planner.post(f"/api/agent/runs/{run_id}/stop").status_code == 409  # already stopped
    assert planner.post("/api/agent/runs").status_code == 202  # no longer blocks a new run


def test_stopped_run_creates_no_more_drafts_and_stays_stopped():
    run_id = _running_run()
    with tenant_transaction(alpine()) as conn:
        assert runner.stop_run(conn, run_id, "planner@alpineoats.test")
    before = po_count()

    runner.execute_run(run_id, alpine(), "Alpine Oats Co.", "rule_based")

    assert po_count() == before
    with owner_engine.connect() as conn:
        row = conn.execute(text("SELECT status, error FROM agent_runs WHERE id = :id"), {"id": run_id}).one()
    assert row.status == "failed" and row.error == "Stopped by planner@alpineoats.test"
