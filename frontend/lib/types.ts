// Shapes returned by the BusinessPilot API (/v1). Decimal values arrive as strings.

export interface TokenBody {
  access_token: string;
  token_type: string;
  expires_in: number;
  user_id: string;
  tenant_id: string;
}

export interface Membership {
  tenant_id: string;
  tenant_name: string;
  role: string;
}

export interface Me {
  user_id: string;
  email: string;
  display_name: string;
  active_tenant_id: string;
  role: string;
  memberships: Membership[];
}

export interface Tenant {
  id: string;
  name: string;
  slug: string;
  status: string;
  timezone: string;
  currency: string;
  role: string;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export type JsonObject = Record<string, unknown>;

export interface BusinessProfile {
  legal_name: string | null;
  display_name: string;
  industry: string;
  description: string | null;
  website_url: string | null;
  phone: string | null;
  email: string | null;
  address: JsonObject;
  serviceable_pin_codes: string[];
  serviceable_regions: string[];
  business_rules: JsonObject;
}

export interface Product {
  id: string;
  sku: string | null;
  name: string;
  description: string | null;
  unit: string | null;
  active: boolean;
  attributes: JsonObject;
  created_at: string;
  updated_at: string;
}

export interface PriceTier {
  id: string;
  product_id: string;
  variant_id: string | null;
  min_quantity: string;
  max_quantity: string | null;
  unit_price: string;
  currency: string;
  valid_from: string | null;
  valid_until: string | null;
}

export interface Variant {
  id: string;
  sku: string | null;
  name: string;
  attributes: JsonObject;
}

export interface Customer {
  id: string;
  company_name: string;
  contact_name: string | null;
  phone: string | null;
  email: string | null;
  city: string | null;
  state: string | null;
  pin_code: string | null;
  business_type: string | null;
  notes: string | null;
  source: string | null;
  created_at: string;
  updated_at: string;
}

export interface Contact {
  id: string;
  name: string;
  role_title: string | null;
  phone: string | null;
  email: string | null;
  is_primary: boolean;
  notes: string | null;
}

export const LEAD_STATUSES = [
  "new",
  "qualified",
  "contacted",
  "interested",
  "quoted",
  "won",
  "lost",
  "suppressed",
] as const;
export type LeadStatus = (typeof LEAD_STATUSES)[number];

export interface Lead {
  id: string;
  customer_id: string | null;
  company_name: string;
  contact_name: string | null;
  phone: string | null;
  email: string | null;
  city: string | null;
  state: string | null;
  pin_code: string | null;
  business_type: string | null;
  source: string;
  source_reference: string | null;
  status: LeadStatus;
  score: number | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface LeadCreateResult {
  lead: Lead;
  dedupe: {
    is_duplicate: boolean;
    matched_on: "phone" | "email" | "source_reference" | "company_city" | null;
    existing_lead_id: string | null;
  };
}

export interface Pipeline {
  counts: Partial<Record<LeadStatus, number>>;
}

export interface ImportJob {
  id: string;
  kind: "leads" | "customers";
  source: string;
  filename: string;
  status: "queued" | "running" | "succeeded" | "failed";
  total_rows: number;
  created_count: number;
  duplicate_count: number;
  error_count: number;
  errors: { row: number; message: string }[];
  created_at: string;
  finished_at: string | null;
}

export const ACTIVITY_TYPES = ["note", "call", "email", "meeting", "whatsapp", "visit"] as const;

export interface Activity {
  id: string;
  lead_id: string | null;
  customer_id: string | null;
  activity_type: (typeof ACTIVITY_TYPES)[number];
  summary: string;
  created_at: string;
}

export const CONSENT_CHANNELS = ["whatsapp", "email", "sms", "phone", "social_dm"] as const;
export const CONSENT_STATUSES = ["granted", "withdrawn", "unknown"] as const;

export interface Consent {
  id: string;
  lead_id: string | null;
  customer_id: string | null;
  channel: (typeof CONSENT_CHANNELS)[number];
  purpose: string;
  status: (typeof CONSENT_STATUSES)[number];
  evidence_source: string | null;
  evidence_reference: string | null;
  created_at: string;
}

export const SUPPRESSION_CHANNELS = ["all", "whatsapp", "email", "sms", "phone"] as const;

export interface Suppression {
  id: string;
  channel: (typeof SUPPRESSION_CHANNELS)[number];
  value_type: "phone" | "email";
  value: string;
  reason: string | null;
  created_at: string;
}
