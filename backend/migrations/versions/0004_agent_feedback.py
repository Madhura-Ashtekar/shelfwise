"""Production feedback on the planning agent.

Two signals, both tied to the run (and so to its model and prompt version):
- implicit: what planners did with each draft. `proposed_quantity` keeps the agent's original
  quantity, so an approval after edits is told apart from an approval as proposed;
- explicit: a planner's rating of a run, with reasons and a comment.

Revision ID: 0004
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE purchase_order_lines ADD COLUMN proposed_quantity int CHECK (proposed_quantity > 0);

        -- Existing agent drafts: the first audited edit of a line holds its original quantity.
        UPDATE purchase_order_lines l
        SET proposed_quantity = COALESCE(
            (SELECT (a.details -> 'changes' -> (l.id::text) ->> 'from')::int
             FROM audit_log a
             WHERE a.action = 'purchase_order.edit_lines' AND a.entity_id = l.purchase_order_id
               AND a.details -> 'changes' ? (l.id::text)
             ORDER BY a.created_at LIMIT 1),
            l.quantity)
        FROM purchase_orders po
        WHERE po.id = l.purchase_order_id AND po.source = 'agent';
        """
    )
    op.execute(
        f"""
        CREATE TABLE agent_run_feedback (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            run_id      uuid NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
            user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            rating      text NOT NULL CHECK (rating IN ('up', 'down')),
            reasons     text[] NOT NULL DEFAULT '{{}}',
            comment     text NOT NULL DEFAULT '' CHECK (length(comment) <= 2000),
            created_at  timestamptz NOT NULL DEFAULT now(),
            updated_at  timestamptz NOT NULL DEFAULT now(),
            UNIQUE (run_id, user_id)
        );
        CREATE INDEX agent_run_feedback_run ON agent_run_feedback (run_id);

        ALTER TABLE agent_run_feedback ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON agent_run_feedback
            USING (tenant_id = {CURRENT_TENANT})
            WITH CHECK (tenant_id = {CURRENT_TENANT});

        GRANT SELECT, INSERT, UPDATE ON agent_run_feedback TO app_user;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE agent_run_feedback; ALTER TABLE purchase_order_lines DROP COLUMN proposed_quantity")
