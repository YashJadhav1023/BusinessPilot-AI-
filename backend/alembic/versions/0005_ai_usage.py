"""AI usage metering (Milestone 3).

Revision ID: 0005_ai_usage
Revises: 0004_invites_throttle
Create Date: 2026-12-01

One row per model call: tokens and estimated cost in INR, used for per-tenant daily and
monthly budget caps. No prompt or reply text is stored here.
"""

from alembic import op

revision = "0005_ai_usage"
down_revision = "0004_invites_throttle"
branch_labels = None
depends_on = None

UPGRADE_SQL = r"""
CREATE TABLE ai_usage (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    task TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    output_tokens INTEGER NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    cost_inr NUMERIC(12,4) NOT NULL DEFAULT 0 CHECK (cost_inr >= 0),
    status TEXT NOT NULL CHECK (status IN ('succeeded','failed','invalid_output')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_ai_usage_tenant_created ON ai_usage(tenant_id, created_at DESC);

ALTER TABLE ai_usage ENABLE ROW LEVEL SECURITY;
ALTER TABLE ai_usage FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON ai_usage
  USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ai_usage")
