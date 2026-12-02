"""Google Calendar: OAuth state, meetings, google provider.

Revision ID: 0008_calendar
Revises: 0007_enquiry_forms
Create Date: 2026-12-02

- oauth_states: one row per "Connect Google" click. The browser callback has no login,
  so it finds its row only by the state hash (app.oauth_state_hash), single use.
- meetings: a meeting reaches Google Calendar only after a staff member records the
  customer's confirmation (blueprint 8.4). The Google event id is derived from the
  meeting id, so retries can never create a second event.
"""

from alembic import op

revision = "0008_calendar"
down_revision = "0007_enquiry_forms"
branch_labels = None
depends_on = None

UPGRADE_SQL = r"""
ALTER TABLE integrations DROP CONSTRAINT integrations_provider_check;
ALTER TABLE integrations ADD CONSTRAINT integrations_provider_check
  CHECK (provider IN ('indiamart','tradeindia','google'));

CREATE TABLE oauth_states (
    state_hash TEXT PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    code_verifier_ciphertext BYTEA NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE oauth_states ENABLE ROW LEVEL SECURITY;
ALTER TABLE oauth_states FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON oauth_states
  USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
CREATE POLICY oauth_states_lookup ON oauth_states FOR SELECT
  USING (state_hash = NULLIF(current_setting('app.oauth_state_hash', true), ''));

CREATE TABLE meetings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    customer_id UUID,
    lead_id UUID,
    title TEXT NOT NULL,
    starts_at TIMESTAMPTZ NOT NULL,
    ends_at TIMESTAMPTZ NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    location_or_link TEXT,
    status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','confirmed','cancelled')),
    confirmation_reference TEXT,
    confirmation_channel TEXT,
    confirmation_note TEXT,
    confirmed_by UUID REFERENCES users(id) ON DELETE SET NULL,
    confirmed_at TIMESTAMPTZ,
    google_event_id TEXT,
    sync_status TEXT NOT NULL DEFAULT 'none'
      CHECK (sync_status IN ('none','not_connected','synced','failed','cancelled','cancel_failed')),
    sync_error TEXT,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, confirmation_reference),
    CHECK (ends_at > starts_at),
    CHECK (customer_id IS NOT NULL OR lead_id IS NOT NULL),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customers(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, lead_id) REFERENCES leads(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_meetings_tenant_starts ON meetings(tenant_id, starts_at);
CREATE TRIGGER trg_meetings_updated_at BEFORE UPDATE ON meetings
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();
ALTER TABLE meetings ENABLE ROW LEVEL SECURITY;
ALTER TABLE meetings FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON meetings
  USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
"""

DOWNGRADE_SQL = r"""
DROP TABLE IF EXISTS meetings;
DROP TABLE IF EXISTS oauth_states;
DELETE FROM integrations WHERE provider = 'google';
ALTER TABLE integrations DROP CONSTRAINT integrations_provider_check;
ALTER TABLE integrations ADD CONSTRAINT integrations_provider_check
  CHECK (provider IN ('indiamart','tradeindia'));
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
