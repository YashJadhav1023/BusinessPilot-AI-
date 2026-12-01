"""Website enquiry forms.

Revision ID: 0007_enquiry_forms
Revises: 0006_ai_usage_pending
Create Date: 2026-12-01

The public submit endpoint has no login. It finds a form only by its public key through
app.form_key (same pattern as invitations), then works inside that form's tenant context.
"""

from alembic import op

revision = "0007_enquiry_forms"
down_revision = "0006_ai_usage_pending"
branch_labels = None
depends_on = None

UPGRADE_SQL = r"""
CREATE TABLE enquiry_forms (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    public_key TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    thank_you_url TEXT,
    active BOOLEAN NOT NULL DEFAULT true,
    submissions INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id)
);
CREATE TRIGGER trg_enquiry_forms_updated_at BEFORE UPDATE ON enquiry_forms
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

ALTER TABLE enquiry_forms ENABLE ROW LEVEL SECURITY;
ALTER TABLE enquiry_forms FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON enquiry_forms
  USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
CREATE POLICY enquiry_forms_public_key_lookup ON enquiry_forms FOR SELECT
  USING (active AND public_key = NULLIF(current_setting('app.form_key', true), ''));
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS enquiry_forms")
