"""Agent drafts -> human approval workflow, optimistic locking, receiving stock."""

import threading

from tests.conftest import login, run_agent


def drafts(client):
    return client.get("/api/purchase-orders", params={"status": "draft"}).json()


def test_agent_drafts_orders_only_for_suppliers_that_need_them(planner):
    run = run_agent(planner)
    assert run["mode"] == "rule_based"
    created = {po["supplier_name"] for po in drafts(planner)}
    # OAT-BAR-1L (Amazon spike) and GRN-CHO-500 / BAR-CHO-12 need stock; Bavarian Mills does not.
    assert created == {"Alpenmilch Co-Packer", "Swiss Cocoa Partners"}
    po = planner.get(f"/api/purchase-orders/{drafts(planner)[0]['id']}").json()
    assert po["source"] == "agent" and po["status"] == "draft" and len(po["rationale"]) > 30


def test_running_the_agent_twice_does_not_duplicate_drafts(planner):
    run_agent(planner)
    first = len(drafts(planner))
    run_agent(planner)
    assert len(drafts(planner)) == first


def test_full_lifecycle_updates_inventory_and_audit(planner, admin):
    run_agent(planner)
    po = next(p for p in drafts(planner) if p["supplier_name"] == "Alpenmilch Co-Packer")
    detail = planner.get(f"/api/purchase-orders/{po['id']}").json()
    line = detail["lines"][0]
    before = planner.get(f"/api/products/{line['product_id']}").json()["product"]["on_hand"]

    version = detail["version"]
    for action in ("approve", "send", "receive"):
        r = planner.post(f"/api/purchase-orders/{po['id']}/transition", json={"action": action, "version": version})
        assert r.status_code == 200, r.text
        version = r.json()["version"]
    assert r.json()["status"] == "received"

    after = planner.get(f"/api/products/{line['product_id']}").json()["product"]["on_hand"]
    assert after == before + line["quantity"]

    actions = [e["action"] for e in admin.get("/api/audit-log").json() if e["entity_id"] == po["id"]]
    assert {
        "purchase_order.draft_created",
        "purchase_order.approve",
        "purchase_order.send",
        "purchase_order.receive",
    } <= set(actions)


def test_invalid_transitions_are_rejected(planner):
    run_agent(planner)
    po = drafts(planner)[0]
    body = {"action": "receive", "version": po["version"]}
    r = planner.post(f"/api/purchase-orders/{po['id']}/transition", json=body)
    assert r.status_code == 409


def test_stale_version_is_rejected(planner):
    run_agent(planner)
    po = drafts(planner)[0]
    detail = planner.get(f"/api/purchase-orders/{po['id']}").json()
    line = detail["lines"][0]
    body = {"version": detail["version"], "lines": [{"line_id": line["id"], "quantity": line["quantity"] + 12}]}
    assert planner.patch(f"/api/purchase-orders/{po['id']}/lines", json=body).status_code == 200
    # Same version again = someone else's edit already happened.
    assert planner.patch(f"/api/purchase-orders/{po['id']}/lines", json=body).status_code == 409


def test_concurrent_approvals_only_one_wins(planner):
    run_agent(planner)
    po = drafts(planner)[0]
    clients = [login("planner@alpineoats.test"), login("admin@alpineoats.test")]
    barrier = threading.Barrier(2)
    codes: list[int] = []

    def approve(client):
        barrier.wait()
        r = client.post(
            f"/api/purchase-orders/{po['id']}/transition", json={"action": "approve", "version": po["version"]}
        )
        codes.append(r.status_code)

    threads = [threading.Thread(target=approve, args=(c,)) for c in clients]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [200, 409]
