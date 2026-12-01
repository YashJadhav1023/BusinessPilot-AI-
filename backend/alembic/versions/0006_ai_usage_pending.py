"""AI usage: allow a 'pending' row that reserves a call before it is made.

Revision ID: 0006_ai_usage_pending
Revises: 0005_ai_usage
Create Date: 2026-12-01

The budget check and the reservation happen in one transaction under a per-tenant
advisory lock, so parallel calls cannot all pass the cap (review finding 5).
"""

from alembic import op

revision = "0006_ai_usage_pending"
down_revision = "0005_ai_usage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE ai_usage DROP CONSTRAINT ai_usage_status_check")
    op.execute(
        "ALTER TABLE ai_usage ADD CONSTRAINT ai_usage_status_check "
        "CHECK (status IN ('pending','succeeded','failed','invalid_output'))"
    )


def downgrade() -> None:
    op.execute("UPDATE ai_usage SET status = 'failed' WHERE status = 'pending'")
    op.execute("ALTER TABLE ai_usage DROP CONSTRAINT ai_usage_status_check")
    op.execute(
        "ALTER TABLE ai_usage ADD CONSTRAINT ai_usage_status_check "
        "CHECK (status IN ('succeeded','failed','invalid_output'))"
    )
