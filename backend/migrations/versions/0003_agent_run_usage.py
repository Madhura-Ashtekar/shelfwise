"""Record what each agent run cost and which prompt it used.

Tokens and model calls per run make cost and latency visible in production, and the
prompt version ties every run back to the prompt that was evaluated.

Revision ID: 0003
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE agent_runs
            ADD COLUMN prompt_version  text,
            ADD COLUMN llm_calls       int NOT NULL DEFAULT 0,
            ADD COLUMN input_tokens    int NOT NULL DEFAULT 0,
            ADD COLUMN output_tokens   int NOT NULL DEFAULT 0,
            ADD COLUMN thinking_tokens int NOT NULL DEFAULT 0
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE agent_runs DROP COLUMN prompt_version, DROP COLUMN llm_calls, DROP COLUMN input_tokens, "
        "DROP COLUMN output_tokens, DROP COLUMN thinking_tokens"
    )
