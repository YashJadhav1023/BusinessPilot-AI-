"""Lead-source integrations (IndiaMART, TradeIndia) and workflow run history.

Revision ID: 0003_lead_sources
Revises: 0002_crm
Create Date: 2026-12-01

Cross-tenant scheduler path (blueprint 2.3: "separate, explicitly audited cross-tenant
service path"): the periodic sync must find which tenants have a lead source connected.
Policy integrations_scheduler_list lets a transaction that set app.service='lead_sync'
SELECT integrations rows. The scheduler code reads only (tenant_id, id, provider), then
does each tenant's sync in that tenant's own context. app.service is set only by server
code, the same trust level as app.tenant_id. Other tables are not affected.
"""

from alembic import op

revision = "0003_lead_sources"
down_revision = "0002_crm"
branch_labels = None
depends_on = None

UPGRADE_SQL = r"""
CREATE FUNCTION current_service() RETURNS text LANGUAGE sql STABLE AS $$
  SELECT NULLIF(current_setting('app.service', true), '')
$$;

CREATE TABLE integrations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    provider TEXT NOT NULL CHECK (provider IN ('indiamart','tradeindia')),
    external_account_id TEXT NOT NULL DEFAULT 'default',
    display_name TEXT,
    scopes TEXT[] NOT NULL DEFAULT '{}',
    access_token_ciphertext BYTEA,
    refresh_token_ciphertext BYTEA,
    token_expires_at TIMESTAMPTZ,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'connected' CHECK (status IN ('connected','expired','revoked','error')),
    last_synced_at TIMESTAMPTZ,
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, provider, external_account_id),
    UNIQUE (tenant_id, id)
);

CREATE TABLE workflow_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    workflow_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
    input_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    result_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    error_code TEXT,
    error_message TEXT,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_workflow_runs_tenant_created ON workflow_runs(tenant_id, created_at DESC);

CREATE TRIGGER trg_integrations_updated_at BEFORE UPDATE ON integrations
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

ALTER TABLE integrations ENABLE ROW LEVEL SECURITY;
ALTER TABLE integrations FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON integrations
  USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
CREATE POLICY integrations_scheduler_list ON integrations FOR SELECT
  USING (current_service() = 'lead_sync' AND status = 'connected');

ALTER TABLE workflow_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflow_runs FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON workflow_runs
  USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
"""

DOWNGRADE_SQL = r"""
DROP TABLE IF EXISTS workflow_runs;
DROP TABLE IF EXISTS integrations;
DROP FUNCTION IF EXISTS current_service();
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
