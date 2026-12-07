"""Initial schema: tenants, auth, planning data, purchase orders, agent runs, audit log.

Multi-tenancy is enforced by Postgres row-level security (RLS): every tenant-owned table
has a policy comparing tenant_id with the `app.tenant_id` setting, which the API sets per
transaction after authenticating the request. The API connects as `app_user`, which does
not own the tables, so the policies always apply to it.

Revision ID: 0001
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TENANT_TABLES = [
    "users",
    "suppliers",
    "products",
    "inventory_levels",
    "sales_daily",
    "purchase_orders",
    "purchase_order_lines",
    "agent_runs",
    "audit_log",
]

CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE tenants (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            name        text NOT NULL,
            created_at  timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE users (
            id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id      uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            email          text NOT NULL UNIQUE CHECK (email = lower(email)),
            full_name      text NOT NULL,
            password_hash  text NOT NULL,
            role           text NOT NULL CHECK (role IN ('admin', 'planner', 'viewer')),
            created_at     timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX users_tenant_idx ON users (tenant_id);

        -- Server-side sessions: the cookie holds a random token, the table holds its SHA-256.
        -- Not tenant-scoped (looked up before the tenant is known), so no RLS. A leaked row
        -- is useless without the original token.
        CREATE TABLE sessions (
            token_hash  text PRIMARY KEY,
            user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            csrf_token  text NOT NULL,
            created_at  timestamptz NOT NULL DEFAULT now(),
            expires_at  timestamptz NOT NULL
        );
        CREATE INDEX sessions_user_idx ON sessions (user_id);

        CREATE TABLE suppliers (
            id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id       uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            name            text NOT NULL,
            lead_time_days  int  NOT NULL CHECK (lead_time_days BETWEEN 1 AND 365),
            notes           text NOT NULL DEFAULT '',
            UNIQUE (tenant_id, name)
        );

        CREATE TABLE products (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id    uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            sku          text NOT NULL,
            name         text NOT NULL,
            category     text NOT NULL,
            supplier_id  uuid NOT NULL REFERENCES suppliers(id),
            unit_cost    numeric(12, 2) NOT NULL CHECK (unit_cost >= 0),
            case_pack    int NOT NULL DEFAULT 1 CHECK (case_pack >= 1),
            moq          int NOT NULL DEFAULT 1 CHECK (moq >= 1),
            UNIQUE (tenant_id, sku)
        );
        CREATE INDEX products_supplier_idx ON products (supplier_id);

        CREATE TABLE inventory_levels (
            tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            product_id  uuid NOT NULL REFERENCES products(id) ON DELETE CASCADE,
            location    text NOT NULL CHECK (location IN ('warehouse', 'amazon_fba')),
            on_hand     int  NOT NULL CHECK (on_hand >= 0),
            updated_at  timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (product_id, location)
        );

        CREATE TABLE sales_daily (
            tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            product_id  uuid NOT NULL REFERENCES products(id) ON DELETE CASCADE,
            channel     text NOT NULL CHECK (channel IN ('shopify', 'amazon', 'wholesale')),
            day         date NOT NULL,
            units       int  NOT NULL CHECK (units >= 0),
            PRIMARY KEY (product_id, channel, day)
        );
        CREATE INDEX sales_daily_tenant_day_idx ON sales_daily (tenant_id, day);

        CREATE TABLE agent_runs (
            id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id       uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            triggered_by    uuid REFERENCES users(id),
            status          text NOT NULL DEFAULT 'running'
                            CHECK (status IN ('running', 'succeeded', 'failed')),
            mode            text NOT NULL CHECK (mode IN ('llm', 'rule_based')),
            model           text,
            summary         text,
            error           text,
            trace           jsonb NOT NULL DEFAULT '[]'::jsonb,
            drafts_created  int NOT NULL DEFAULT 0,
            started_at      timestamptz NOT NULL DEFAULT now(),
            finished_at     timestamptz
        );
        CREATE INDEX agent_runs_tenant_started_idx ON agent_runs (tenant_id, started_at DESC);
        -- At most one running agent per tenant.
        CREATE UNIQUE INDEX agent_runs_one_running_idx ON agent_runs (tenant_id) WHERE status = 'running';

        CREATE TABLE purchase_orders (
            id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id        uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            po_number        int  NOT NULL,
            supplier_id      uuid NOT NULL REFERENCES suppliers(id),
            status           text NOT NULL DEFAULT 'draft' CHECK (
                                 status IN ('draft', 'approved', 'rejected', 'sent', 'received', 'cancelled')),
            source           text NOT NULL CHECK (source IN ('agent', 'user')),
            agent_run_id     uuid REFERENCES agent_runs(id),
            rationale        text NOT NULL DEFAULT '',
            version          int  NOT NULL DEFAULT 1,
            created_by       uuid REFERENCES users(id),
            decided_by       uuid REFERENCES users(id),
            decision_note    text,
            created_at       timestamptz NOT NULL DEFAULT now(),
            updated_at       timestamptz NOT NULL DEFAULT now(),
            approved_at      timestamptz,
            sent_at          timestamptz,
            received_at      timestamptz,
            UNIQUE (tenant_id, po_number)
        );
        CREATE INDEX purchase_orders_tenant_status_idx ON purchase_orders (tenant_id, status);

        CREATE TABLE purchase_order_lines (
            id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id          uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            purchase_order_id  uuid NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
            product_id         uuid NOT NULL REFERENCES products(id),
            quantity           int  NOT NULL CHECK (quantity > 0),
            unit_cost          numeric(12, 2) NOT NULL CHECK (unit_cost >= 0),
            UNIQUE (purchase_order_id, product_id)
        );

        -- Append-only: the API role gets INSERT and SELECT, never UPDATE or DELETE.
        CREATE TABLE audit_log (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id    uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            actor_type   text NOT NULL CHECK (actor_type IN ('user', 'agent', 'system')),
            actor_id     uuid,
            actor_label  text NOT NULL,
            action       text NOT NULL,
            entity_type  text NOT NULL,
            entity_id    uuid,
            details      jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at   timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX audit_log_tenant_created_idx ON audit_log (tenant_id, created_at DESC);

        -- PO numbers are per tenant (PO-1001, PO-1002, ...), assigned on insert.
        CREATE FUNCTION assign_po_number() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            -- Serialise number assignment per tenant to avoid duplicate numbers.
            PERFORM pg_advisory_xact_lock(hashtext('po_number:' || NEW.tenant_id::text));
            SELECT COALESCE(MAX(po_number), 1000) + 1 INTO NEW.po_number
              FROM purchase_orders WHERE tenant_id = NEW.tenant_id;
            RETURN NEW;
        END $$;
        -- SECURITY DEFINER is not needed: the MAX() runs under the caller's RLS policy,
        -- which already limits it to the caller's tenant.
        CREATE TRIGGER purchase_orders_number BEFORE INSERT ON purchase_orders
            FOR EACH ROW EXECUTE FUNCTION assign_po_number();
        """
    )

    # --- Row-level security -------------------------------------------------------------
    op.execute(
        f"""
        ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON tenants
            USING (id = {CURRENT_TENANT});
        """
    )
    for table in TENANT_TABLES:
        op.execute(
            f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY tenant_isolation ON {table}
                USING (tenant_id = {CURRENT_TENANT})
                WITH CHECK (tenant_id = {CURRENT_TENANT});
            """
        )

    # Extra guard for the agent: even with a bug in the tool code, the database refuses
    # any purchase order from the agent role that is not an agent-sourced draft.
    op.execute(
        """
        CREATE POLICY agent_inserts_drafts_only ON purchase_orders AS RESTRICTIVE
            FOR INSERT TO agent_role
            WITH CHECK (status = 'draft' AND source = 'agent');
        """
    )

    # Login runs before the tenant is known. Instead of exempting `users` from RLS, expose
    # exactly one narrow lookup through a SECURITY DEFINER function.
    op.execute(
        """
        CREATE FUNCTION auth_find_user(p_email text)
        RETURNS TABLE (id uuid, tenant_id uuid, password_hash text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
            SELECT u.id, u.tenant_id, u.password_hash FROM users u WHERE u.email = lower(p_email)
        $$;
        REVOKE ALL ON FUNCTION auth_find_user(text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION auth_find_user(text) TO app_user;
        """
    )

    # --- Grants (least privilege) -------------------------------------------------------
    op.execute(
        """
        GRANT USAGE ON SCHEMA public TO app_user, agent_role;

        GRANT SELECT ON tenants, users, suppliers, products, sales_daily TO app_user;
        GRANT SELECT, INSERT, DELETE ON sessions TO app_user;
        GRANT SELECT, INSERT, UPDATE ON inventory_levels TO app_user;
        GRANT SELECT, INSERT, UPDATE ON purchase_orders, purchase_order_lines TO app_user;
        GRANT DELETE ON purchase_order_lines TO app_user;
        GRANT SELECT, INSERT, UPDATE ON agent_runs TO app_user;
        GRANT SELECT, INSERT ON audit_log TO app_user;

        GRANT SELECT ON tenants, suppliers, products, sales_daily, inventory_levels,
                        purchase_orders, purchase_order_lines TO agent_role;
        GRANT INSERT ON purchase_orders, purchase_order_lines, audit_log TO agent_role;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION IF EXISTS auth_find_user(text);
        DROP TABLE IF EXISTS audit_log, purchase_order_lines, purchase_orders, agent_runs,
            sales_daily, inventory_levels, products, suppliers, sessions, users, tenants CASCADE;
        DROP FUNCTION IF EXISTS assign_po_number();
        """
    )
