"""Staff invitations and login throttling.

Revision ID: 0004_invites_throttle
Revises: 0003_lead_sources
Create Date: 2026-12-01

- invitations: tenant-owned. The accept flow (no login yet) finds an invitation only by
  its token hash through app.invite_token_hash, the same pattern as refresh tokens.
- login_throttle: not tenant data. A row is visible only when app.throttle_key equals its
  key (an HMAC of email or email+IP), so one request can read just its own counters.
"""

from alembic import op

revision = "0004_invites_throttle"
down_revision = "0003_lead_sources"
branch_labels = None
depends_on = None

UPGRADE_SQL = r"""
CREATE TABLE invitations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    email CITEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin','manager','sales','marketing','viewer')),
    token_hash TEXT NOT NULL UNIQUE,
    invited_by UUID REFERENCES users(id) ON DELETE SET NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    accepted_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id)
);
CREATE INDEX idx_invitations_tenant_created ON invitations(tenant_id, created_at DESC);
-- One open invitation per email per workspace.
CREATE UNIQUE INDEX uq_invitations_open ON invitations(tenant_id, email)
  WHERE accepted_at IS NULL AND revoked_at IS NULL;

ALTER TABLE invitations ENABLE ROW LEVEL SECURITY;
ALTER TABLE invitations FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON invitations
  USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
CREATE POLICY invitations_token_lookup ON invitations FOR SELECT
  USING (token_hash = NULLIF(current_setting('app.invite_token_hash', true), ''));

CREATE TABLE login_throttle (
    key_hash TEXT PRIMARY KEY,
    failures INTEGER NOT NULL DEFAULT 0,
    window_start TIMESTAMPTZ NOT NULL DEFAULT now(),
    locked_until TIMESTAMPTZ
);
ALTER TABLE login_throttle ENABLE ROW LEVEL SECURITY;
ALTER TABLE login_throttle FORCE ROW LEVEL SECURITY;
CREATE POLICY login_throttle_own_key ON login_throttle
  USING (key_hash = NULLIF(current_setting('app.throttle_key', true), ''))
  WITH CHECK (key_hash = NULLIF(current_setting('app.throttle_key', true), ''));
"""

DOWNGRADE_SQL = r"""
DROP TABLE IF EXISTS login_throttle;
DROP TABLE IF EXISTS invitations;
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
