"""Production feedback: planner decisions on agent drafts and ratings, rolled up per run and version."""

from tests.conftest import run_agent


def _drafts(client, run_id):
    return client.get(f"/api/agent/runs/{run_id}").json()["drafts"]


def _po(client, po_id):
    return client.get(f"/api/purchase-orders/{po_id}").json()


def test_planner_decisions_on_drafts_become_outcomes_per_run_and_version(planner):
    run = run_agent(planner)
    drafts = _drafts(planner, run["id"])
    assert len(drafts) == 2 and all(d["outcome"] == "pending" for d in drafts)
    accepted, edited = drafts

    # Approve one as proposed.
    po = _po(planner, accepted["id"])
    planner.post(f"/api/purchase-orders/{po['id']}/transition", json={"action": "approve", "version": po["version"]})

    # Edit a quantity on the other, then approve it.
    po = _po(planner, edited["id"])
    line = po["lines"][0]
    assert line["proposed_quantity"] == line["quantity"]
    new_qty = line["quantity"] + 2 * line["case_pack"]
    body = {"version": po["version"], "lines": [{"line_id": line["id"], "quantity": new_qty}]}
    po = planner.patch(f"/api/purchase-orders/{po['id']}/lines", json=body).json()
    assert po["lines"][0]["proposed_quantity"] == line["quantity"]  # the agent's figure is kept
    planner.post(f"/api/purchase-orders/{po['id']}/transition", json={"action": "approve", "version": po["version"]})

    outcomes = {d["id"]: d["outcome"] for d in _drafts(planner, run["id"])}
    assert outcomes == {accepted["id"]: "accepted", edited["id"]: "edited"}

    history = planner.get("/api/agent/history").json()
    row = next(r for r in history["runs"] if r["id"] == run["id"])
    assert row["outcomes"] == {"accepted": 1, "edited": 1, "rejected": 0, "pending": 0}
    assert row["version"] == "rule-based" and row["cost_usd"] == 0.0
    version = next(v for v in history["versions"] if v["version"] == "rule-based")
    assert version["decided"] == 2 and version["accepted_share"] == 0.5 and version["edited_share"] == 0.5
    assert version["avg_quantity_change"] > 0


def test_rejection_counts_against_the_version(planner):
    run = run_agent(planner)
    for d in _drafts(planner, run["id"]):
        po = _po(planner, d["id"])
        body = {"action": "reject", "version": po["version"], "note": "Supplier changed terms"}
        planner.post(f"/api/purchase-orders/{po['id']}/transition", json=body)
    drafts = _drafts(planner, run["id"])
    assert {d["outcome"] for d in drafts} == {"rejected"}
    assert drafts[0]["decision_note"] == "Supplier changed terms"
    version = planner.get("/api/agent/history").json()["versions"][0]
    assert version["rejected_share"] == 1.0


def test_a_planner_rates_a_run_once_and_can_change_their_mind(planner, admin):
    run = run_agent(planner)
    url = f"/api/agent/runs/{run['id']}/feedback"
    body = {"rating": "down", "reasons": ["wrong_quantity", "wrong_quantity"], "comment": " Too much granola "}
    r = planner.put(url, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["feedback"][0]["reasons"] == ["wrong_quantity"]
    assert r.json()["feedback"][0]["comment"] == "Too much granola"

    planner.put(url, json={"rating": "up", "reasons": ["wrong_quantity"]})  # reasons only explain a thumbs down
    admin.put(url, json={"rating": "down", "reasons": ["missed_context"]})
    feedback = planner.get(f"/api/agent/runs/{run['id']}").json()["feedback"]
    assert sorted((f["rating"], tuple(f["reasons"])) for f in feedback) == [("down", ("missed_context",)), ("up", ())]

    version = planner.get("/api/agent/history").json()["versions"][0]
    assert (version["thumbs_up"], version["thumbs_down"], version["approval_rating"]) == (1, 1, 0.5)
    assert any(e["action"] == "agent_run.rated" for e in admin.get("/api/audit-log").json())


def test_feedback_input_is_validated_and_viewers_cannot_rate(planner, viewer):
    run = run_agent(planner)
    url = f"/api/agent/runs/{run['id']}/feedback"
    assert planner.put(url, json={"rating": "meh"}).status_code == 422
    assert planner.put(url, json={"rating": "down", "reasons": ["made_up"]}).status_code == 422
    assert planner.put(url, json={"rating": "up", "comment": "x" * 2001}).status_code == 422
    assert planner.put(url, json={"rating": "up", "extra": 1}).status_code == 422
    assert viewer.put(url, json={"rating": "up"}).status_code == 403
    assert planner.put("/api/agent/runs/00000000-0000-0000-0000-000000000000/feedback",
                       json={"rating": "up"}).status_code == 404  # fmt: skip


def test_feedback_and_history_stay_inside_the_tenant(planner, other_tenant_admin):
    run = run_agent(planner)
    planner.put(f"/api/agent/runs/{run['id']}/feedback", json={"rating": "up"})
    assert other_tenant_admin.put(f"/api/agent/runs/{run['id']}/feedback", json={"rating": "down"}).status_code == 404
    history = other_tenant_admin.get("/api/agent/history").json()
    assert all(r["id"] != run["id"] for r in history["runs"])
    assert all(v["thumbs_up"] == 0 for v in history["versions"])
