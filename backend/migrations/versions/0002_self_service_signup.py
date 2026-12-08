"""Self-service sign-up: let the API create a workspace.

The API (app_user) may now insert tenants, users and sample catalog rows. Row-level
security still applies: an insert is only accepted when its tenant id matches the
transaction's app.tenant_id, so a sign-up can only ever write into its own new workspace.

Revision ID: 0002
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT INSERT ON tenants, users, suppliers, products, sales_daily TO app_user")


def downgrade() -> None:
    op.execute("REVOKE INSERT ON tenants, users, suppliers, products, sales_daily FROM app_user")
