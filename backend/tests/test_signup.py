"""Self-service sign-up creates an isolated workspace with sample data."""

from fastapi.testclient import TestClient

from app.main import app
from app.routers.auth import signup_throttle
from tests.conftest import login

NEW = {
    "company_name": "Reviewer Foods",
    "full_name": "Rae Reviewer",
    "email": "Rae@Example.com",
    "password": "a-long-password",
}


def signup(body: dict = NEW) -> tuple[TestClient, object]:
    signup_throttle.clear()
    client = TestClient(app)
    r = client.post("/api/auth/signup", json=body)
    if r.status_code == 201:
        client.headers["X-CSRF-Token"] = client.cookies["sw_csrf"]
    return client, r


def test_signup_creates_a_populated_workspace_and_signs_in():
    client, r = signup()
    assert r.status_code == 201, r.text
    me = r.json()
    assert me["email"] == "rae@example.com" and me["role"] == "admin" and me["tenant_name"] == "Reviewer Foods"

    dash = client.get("/api/dashboard").json()
    skus = {p["sku"] for p in dash["products"]}
    assert "OAT-BAR-1L" in skus and len(skus) == 10

    # The new admin can run the agent in their own workspace.
    run = client.post("/api/agent/runs")
    assert run.status_code == 202
    assert client.get(f"/api/agent/runs/{run.json()['id']}").json()["status"] == "succeeded"

    # And can sign in again later with the same password.
    assert login("rae@example.com", "a-long-password").get("/api/auth/me").status_code == 200


def test_workspaces_are_isolated_from_the_demo_tenants(planner):
    client, _ = signup()
    assert client.get("/api/purchase-orders").json() == []  # nothing leaks in from the demo brand
    client.post("/api/agent/runs")  # drafts some orders of its own
    mine = {o["id"] for o in client.get("/api/purchase-orders").json()}
    demo = {o["id"] for o in planner.get("/api/purchase-orders").json()}
    assert mine and demo and not (mine & demo)
    demo_po = next(iter(demo))
    assert client.get(f"/api/purchase-orders/{demo_po}").status_code == 404


def test_duplicate_email_is_rejected():
    signup()
    _, r = signup({**NEW, "company_name": "Someone Else"})
    assert r.status_code == 409
    _, r = signup({**NEW, "email": "planner@alpineoats.test"})
    assert r.status_code == 409


def test_weak_input_is_rejected():
    for bad in ({**NEW, "password": "short"}, {**NEW, "email": "not-an-email"}, {**NEW, "role": "admin"}):
        _, r = signup(bad)
        assert r.status_code == 422, bad


def test_signups_are_rate_limited_per_ip():
    signup_throttle.clear()
    client = TestClient(app)
    codes = [
        client.post("/api/auth/signup", json={**NEW, "email": f"user{i}@example.com"}).status_code for i in range(7)
    ]
    assert codes[:5] == [201] * 5 and codes[5:] == [429, 429]
