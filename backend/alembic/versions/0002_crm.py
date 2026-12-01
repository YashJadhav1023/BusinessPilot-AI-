"""CRM: products, variants, price tiers, customers, contacts, leads, activities,
consent, suppression list and CSV import jobs.

Revision ID: 0002_crm
Revises: 0001_identity_tenancy
Create Date: 2026-12-01

Blueprint corrections applied here
- 6: lead provenance dedupe uses a partial unique index (source_reference NOT NULL).
- 7: updated_at is maintained by triggers.
- 8: every reference between tenant-owned rows is a composite (tenant_id, id)
     foreign key, so a row can never point at another tenant's row even when
     the UUID is known. (FK checks bypass RLS, so RLS alone does not prevent it.)
"""

from alembic import op

revision = "0002_crm"
down_revision = "0001_identity_tenancy"
branch_labels = None
depends_on = None

TENANT_TABLES = [
    "products",
    "product_variants",
    "price_lists",
    "customers",
    "contacts",
    "leads",
    "activities",
    "consent_records",
    "suppression_entries",
    "import_jobs",
]

UPDATED_AT_TABLES = ["products", "product_variants", "customers", "contacts", "leads"]

UPGRADE_SQL = r"""
CREATE TABLE products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    sku TEXT,
    name TEXT NOT NULL,
    description TEXT,
    unit TEXT NOT NULL DEFAULT 'piece',
    active BOOLEAN NOT NULL DEFAULT true,
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, sku),
    UNIQUE (tenant_id, id)
);
CREATE INDEX idx_products_tenant_name ON products(tenant_id, name);

CREATE TABLE product_variants (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    product_id UUID NOT NULL,
    sku TEXT,
    name TEXT NOT NULL,
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, product_id, name),
    FOREIGN KEY (tenant_id, product_id) REFERENCES products(tenant_id, id) ON DELETE CASCADE
);

CREATE TABLE price_lists (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    product_id UUID NOT NULL,
    variant_id UUID,
    min_quantity NUMERIC(14,3) NOT NULL DEFAULT 1 CHECK (min_quantity > 0),
    max_quantity NUMERIC(14,3),
    unit_price NUMERIC(14,2) NOT NULL CHECK (unit_price >= 0),
    currency CHAR(3) NOT NULL DEFAULT 'INR',
    valid_from TIMESTAMPTZ,
    valid_until TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (max_quantity IS NULL OR max_quantity >= min_quantity),
    CHECK (valid_from IS NULL OR valid_until IS NULL OR valid_until > valid_from),
    FOREIGN KEY (tenant_id, product_id) REFERENCES products(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, variant_id) REFERENCES product_variants(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_price_lists_tenant_product ON price_lists(tenant_id, product_id);

CREATE TABLE customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    company_name TEXT NOT NULL,
    contact_name TEXT,
    phone TEXT,
    phone_normalized TEXT,
    email CITEXT,
    city TEXT,
    state TEXT,
    pin_code CHAR(6),
    business_type TEXT,
    notes TEXT,
    source TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id)
);
CREATE INDEX idx_customers_tenant_company ON customers(tenant_id, company_name);
CREATE INDEX idx_customers_tenant_phone ON customers(tenant_id, phone_normalized);
CREATE INDEX idx_customers_tenant_email ON customers(tenant_id, email);

CREATE TABLE contacts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    customer_id UUID NOT NULL,
    name TEXT NOT NULL,
    role_title TEXT,
    phone TEXT,
    phone_normalized TEXT,
    email CITEXT,
    is_primary BOOLEAN NOT NULL DEFAULT false,
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customers(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_contacts_tenant_customer ON contacts(tenant_id, customer_id);

CREATE TABLE leads (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    customer_id UUID,
    company_name TEXT NOT NULL,
    company_key TEXT NOT NULL,
    contact_name TEXT,
    phone TEXT,
    phone_normalized TEXT,
    email CITEXT,
    city TEXT,
    state TEXT,
    pin_code CHAR(6),
    business_type TEXT,
    source TEXT NOT NULL,
    source_reference TEXT,
    status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','qualified','contacted','interested','quoted','won','lost','suppressed')),
    score INTEGER CHECK (score BETWEEN 0 AND 100),
    score_evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customers(tenant_id, id) ON DELETE SET NULL (customer_id)
);
CREATE UNIQUE INDEX uq_leads_source_reference ON leads(tenant_id, source, source_reference)
  WHERE source_reference IS NOT NULL;
CREATE INDEX idx_leads_tenant_status_created ON leads(tenant_id, status, created_at DESC);
CREATE INDEX idx_leads_tenant_phone ON leads(tenant_id, phone_normalized);
CREATE INDEX idx_leads_tenant_email ON leads(tenant_id, email);
CREATE INDEX idx_leads_tenant_company_key ON leads(tenant_id, company_key);

CREATE TABLE activities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    lead_id UUID,
    customer_id UUID,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    activity_type TEXT NOT NULL CHECK (activity_type IN ('note','call','email','meeting','whatsapp','visit','status_change')),
    summary TEXT NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (lead_id IS NOT NULL OR customer_id IS NOT NULL),
    FOREIGN KEY (tenant_id, lead_id) REFERENCES leads(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customers(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_activities_tenant_created ON activities(tenant_id, occurred_at DESC);

CREATE TABLE consent_records (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    customer_id UUID,
    lead_id UUID,
    channel TEXT NOT NULL CHECK (channel IN ('whatsapp','email','sms','phone','social_dm')),
    purpose TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('granted','withdrawn','unknown')),
    evidence_source TEXT,
    evidence_reference TEXT,
    captured_at TIMESTAMPTZ,
    withdrawn_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (customer_id IS NOT NULL OR lead_id IS NOT NULL),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customers(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, lead_id) REFERENCES leads(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_consent_tenant_channel ON consent_records(tenant_id, channel, status);

CREATE TABLE suppression_entries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    channel TEXT NOT NULL CHECK (channel IN ('all','whatsapp','email','sms','phone')),
    value_type TEXT NOT NULL CHECK (value_type IN ('phone','email')),
    value_normalized TEXT NOT NULL,
    reason TEXT,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, channel, value_type, value_normalized)
);

CREATE TABLE import_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('leads','customers')),
    source TEXT NOT NULL,
    filename TEXT,
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed')),
    payload BYTEA,
    total_rows INTEGER NOT NULL DEFAULT 0,
    created_count INTEGER NOT NULL DEFAULT 0,
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    errors JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ
);
CREATE INDEX idx_import_jobs_tenant_created ON import_jobs(tenant_id, created_at DESC);
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)
    for table in UPDATED_AT_TABLES:
        op.execute(
            f"CREATE TRIGGER trg_{table}_updated_at BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
        )
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id())"
        )


def downgrade() -> None:
    for table in reversed(TENANT_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
