"""Tenant isolation (enforced by Postgres RLS) and role-based access control."""

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

from tests.conftest import tenant_id

app_engine = create_engine(os.environ["DATABASE_URL"])


def test_dashboard_only_shows_own_products(planner, other_tenant_admin):
    alpine = {p["sku"] for p in planner.get("/api/dashboard").json()["products"]}
    nordic = {p["sku"] for p in other_tenant_admin.get("/api/dashboard").json()["products"]}
    assert "OAT-BAR-1L" in alpine and "SKN-SER-30" in nordic
    assert alpine.isdisjoint(nordic)


def test_other_tenants_records_do_not_exist_for_you(planner, other_tenant_admin):
    po = planner.get("/api/purchase-orders").json()[0]
    product = planner.get("/api/dashboard").json()["products"][0]

    # Guessing or leaking an ID does not help: RLS hides the row, so the API answers 404.
    assert other_tenant_admin.get(f"/api/purchase-orders/{po['id']}").status_code == 404
    assert other_tenant_admin.get(f"/api/products/{product['id']}").status_code == 404
    r = other_tenant_admin.post(
        f"/api/purchase-orders/{po['id']}/transition", json={"action": "send", "version": po["version"]}
    )
    assert r.status_code == 404


def test_database_enforces_isolation_even_without_app_filters():
    with app_engine.begin() as conn:
        # No tenant set: the restricted role sees nothing at all.
        assert conn.execute(text("SELECT count(*) FROM products")).scalar_one() == 0

    with app_engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id("Nordic Skin")})
        skus = {r.sku for r in conn.execute(text("SELECT sku FROM products"))}
        assert skus == {"SKN-SER-30", "SKN-CRM-50", "SKN-CLN-150"}


def test_cannot_write_rows_into_another_tenant():
    with pytest.raises(ProgrammingError, match="row-level security"):
        with app_engine.begin() as conn:
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id("Nordic Skin")})
            conn.execute(
                text(
                    "INSERT INTO audit_log (tenant_id, actor_type, actor_label, action, entity_type) "
                    "VALUES (:t, 'user', 'x', 'x', 'x')"
                ),
                {"t": tenant_id("Alpine Oats Co.")},
            )


def test_audit_log_is_append_only_for_the_app():
    with pytest.raises(ProgrammingError, match="permission denied"):
        with app_engine.begin() as conn:
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id("Alpine Oats Co.")})
            conn.execute(text("DELETE FROM audit_log"))


def test_viewer_is_read_only(viewer):
    assert viewer.get("/api/dashboard").status_code == 200
    po = viewer.get("/api/purchase-orders").json()[0]
    assert (
        viewer.post(
            f"/api/purchase-orders/{po['id']}/transition", json={"action": "send", "version": po["version"]}
        ).status_code
        == 403
    )
    assert viewer.post("/api/agent/runs").status_code == 403


def test_only_admins_read_the_audit_log(planner, admin):
    assert planner.get("/api/audit-log").status_code == 403
    entries = admin.get("/api/audit-log").json()
    assert any(e["action"] == "auth.login" for e in entries)
