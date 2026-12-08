from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import PASSWORD, login


def test_login_sets_secure_cookies_and_me_works():
    client = TestClient(app)
    r = client.post("/api/auth/login", json={"email": "Planner@AlpineOats.test", "password": PASSWORD})
    assert r.status_code == 200
    set_cookie = r.headers.get_list("set-cookie")
    session = next(c for c in set_cookie if c.startswith("sw_session="))
    csrf = next(c for c in set_cookie if c.startswith("sw_csrf="))
    assert "HttpOnly" in session and "SameSite=lax" in session
    assert "HttpOnly" not in csrf  # the frontend must be able to read this one

    me = client.get("/api/auth/me").json()
    assert me["role"] == "planner" and me["tenant_name"] == "Alpine Oats Co."
    assert "password_hash" not in me


def test_wrong_password_and_unknown_user_look_the_same():
    client = TestClient(app)
    wrong = client.post("/api/auth/login", json={"email": "planner@alpineoats.test", "password": "nope"})
    unknown = client.post("/api/auth/login", json={"email": "ghost@alpineoats.test", "password": "nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_repeated_failures_are_throttled():
    client = TestClient(app)
    body = {"email": "planner@alpineoats.test", "password": "wrong"}
    codes = [client.post("/api/auth/login", json=body).status_code for _ in range(6)]
    assert codes[:5] == [401] * 5
    assert codes[5] == 429
    # Even the right password is refused while throttled.
    assert client.post("/api/auth/login", json={**body, "password": PASSWORD}).status_code == 429


def test_requests_without_session_are_rejected():
    client = TestClient(app)
    assert client.get("/api/dashboard").status_code == 401
    client.cookies.set("sw_session", "forged-token")
    assert client.get("/api/dashboard").status_code == 401


def test_state_changing_requests_need_csrf_token(planner):
    del planner.headers["X-CSRF-Token"]
    assert planner.post("/api/agent/runs").status_code == 403
    planner.headers["X-CSRF-Token"] = "not-the-right-token"
    assert planner.post("/api/agent/runs").status_code == 403


def test_logout_revokes_session_server_side():
    client = login("planner@alpineoats.test")
    stolen_cookie = client.cookies["sw_session"]
    assert client.post("/api/auth/logout").status_code == 204

    attacker = TestClient(app)
    attacker.cookies.set("sw_session", stolen_cookie)
    assert attacker.get("/api/auth/me").status_code == 401


def test_unknown_fields_are_rejected():
    client = TestClient(app)
    r = client.post("/api/auth/login", json={"email": "a@b.test", "password": "x", "role": "admin"})
    assert r.status_code == 422


def test_session_check_is_200_when_signed_out_and_returns_the_user_when_signed_in(planner):
    anonymous = TestClient(app)
    assert anonymous.get("/api/auth/session").status_code == 200
    assert anonymous.get("/api/auth/session").json() == {"user": None}

    anonymous.cookies.set("sw_session", "not-a-real-token")
    assert anonymous.get("/api/auth/session").json() == {"user": None}

    assert planner.get("/api/auth/session").json()["user"]["email"] == "planner@alpineoats.test"
