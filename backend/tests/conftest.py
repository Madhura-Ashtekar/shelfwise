"""Integration tests run against a real Postgres (migrated, with roles from db/roles.sql).

Env vars (defaults match docker-compose / CI):
  MIGRATION_DATABASE_URL  owner connection, used to reseed before each test
  DATABASE_URL            restricted app_user connection, used by the app under test
"""

import os

os.environ.setdefault("MIGRATION_DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/shelfwise_test")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://app_user:app_password@localhost:5432/shelfwise_test")
# Tests never call a real model API; the agent runs rule-based unless a test fakes a provider.
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["GEMINI_API_KEY"] = ""
os.environ["SEED_PASSWORD"] = PASSWORD = "test-password"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app import seed  # noqa: E402
from app.main import app  # noqa: E402
from app.routers.auth import throttle  # noqa: E402

owner_engine = create_engine(os.environ["MIGRATION_DATABASE_URL"])


@pytest.fixture(autouse=True)
def fresh_data():
    seed.seed(os.environ["MIGRATION_DATABASE_URL"], PASSWORD)
    throttle.clear()
    yield


def login(email: str, password: str = PASSWORD) -> TestClient:
    client = TestClient(app)
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    client.headers["X-CSRF-Token"] = client.cookies["sw_csrf"]
    return client


@pytest.fixture
def planner() -> TestClient:
    return login("planner@alpineoats.test")


@pytest.fixture
def admin() -> TestClient:
    return login("admin@alpineoats.test")


@pytest.fixture
def viewer() -> TestClient:
    return login("viewer@alpineoats.test")


@pytest.fixture
def other_tenant_admin() -> TestClient:
    return login("admin@nordicskin.test")


def tenant_id(name: str) -> str:
    with owner_engine.connect() as conn:
        return str(conn.execute(text("SELECT id FROM tenants WHERE name = :n"), {"n": name}).scalar_one())


def run_agent(client: TestClient) -> dict:
    r = client.post("/api/agent/runs")
    assert r.status_code == 202, r.text
    # TestClient runs background tasks before returning, so the run is finished here.
    run = client.get(f"/api/agent/runs/{r.json()['id']}").json()
    assert run["status"] == "succeeded", run
    return run
