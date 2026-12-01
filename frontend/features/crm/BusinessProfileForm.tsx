"use client";

import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field, Notice, PageHeader } from "@/components/ui";
import { describeError } from "@/lib/api";
import { useResource } from "@/lib/hooks";
import type { BusinessProfile, JsonObject } from "@/lib/types";

const PIN_RE = /^\d{6}$/;

function splitList(value: string): string[] {
  return value
    .split(/[,\n]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function parseObject(label: string, value: string): JsonObject {
  if (!value.trim()) return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(value);
  } catch {
    throw new Error(`${label} must be valid JSON.`);
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error(`${label} must be a JSON object, for example {"city": "Pune"}.`);
  }
  return parsed as JsonObject;
}

export function BusinessProfilePage() {
  const { data, error, loading, setData } = useResource<BusinessProfile>("/business/profile");
  return (
    <section>
      <PageHeader title="Business profile" />
      {loading && !data ? <p className="muted">Loading…</p> : null}
      {!loading && !data && error ? <Notice message={`No saved profile yet (${error}). Fill in the form to create one.`} /> : null}
      {!loading || data ? <ProfileForm key={JSON.stringify(data)} profile={data} onSaved={setData} /> : null}
    </section>
  );
}

function ProfileForm({ profile, onSaved }: { profile: BusinessProfile | null; onSaved: (p: BusinessProfile) => void }) {
  const api = useApi();
  const [form, setForm] = useState(() => ({
    legal_name: profile?.legal_name ?? "",
    display_name: profile?.display_name ?? "",
    industry: profile?.industry ?? "",
    description: profile?.description ?? "",
    website_url: profile?.website_url ?? "",
    phone: profile?.phone ?? "",
    email: profile?.email ?? "",
    address: profile ? JSON.stringify(profile.address ?? {}, null, 2) : "{}",
    serviceable_pin_codes: (profile?.serviceable_pin_codes ?? []).join(", "),
    serviceable_regions: (profile?.serviceable_regions ?? []).join(", "),
    business_rules: profile ? JSON.stringify(profile.business_rules ?? {}, null, 2) : "{}",
  }));
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    let body: Record<string, unknown>;
    try {
      const pins = splitList(form.serviceable_pin_codes);
      const bad = pins.filter((p) => !PIN_RE.test(p));
      if (bad.length) throw new Error(`PIN codes must be 6 digits: ${bad.join(", ")}`);
      body = {
        legal_name: form.legal_name || null,
        display_name: form.display_name,
        industry: form.industry,
        description: form.description || null,
        website_url: form.website_url || null,
        phone: form.phone || null,
        email: form.email || null,
        address: parseObject("Address", form.address),
        serviceable_pin_codes: pins,
        serviceable_regions: splitList(form.serviceable_regions),
        business_rules: parseObject("Business rules", form.business_rules),
      };
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invalid input.");
      return;
    }
    setBusy(true);
    try {
      onSaved(await api.put<BusinessProfile>("/business/profile", body));
      setNotice("Profile saved.");
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card" onSubmit={onSubmit}>
      <ErrorBanner message={error} />
      <Notice message={notice} />
      <div className="form-grid">
        <Field label="Display name *">
          <input required value={form.display_name} onChange={set("display_name")} />
        </Field>
        <Field label="Legal name">
          <input value={form.legal_name} onChange={set("legal_name")} />
        </Field>
        <Field label="Industry *">
          <input required value={form.industry} onChange={set("industry")} />
        </Field>
        <Field label="Website">
          <input type="url" placeholder="https://" value={form.website_url} onChange={set("website_url")} />
        </Field>
        <Field label="Phone">
          <input type="tel" value={form.phone} onChange={set("phone")} />
        </Field>
        <Field label="Email">
          <input type="email" value={form.email} onChange={set("email")} />
        </Field>
        <div className="wide">
          <Field label="Description">
            <textarea value={form.description} onChange={set("description")} />
          </Field>
        </div>
        <div className="wide">
          <Field label="Serviceable PIN codes" hint="6-digit PIN codes separated by commas">
            <textarea value={form.serviceable_pin_codes} onChange={set("serviceable_pin_codes")} />
          </Field>
        </div>
        <div className="wide">
          <Field label="Serviceable regions" hint="Separated by commas, e.g. Maharashtra, Gujarat">
            <input value={form.serviceable_regions} onChange={set("serviceable_regions")} />
          </Field>
        </div>
        <div className="wide">
          <Field label="Address (JSON object)" hint='e.g. {"line1": "...", "city": "Pune", "state": "Maharashtra", "pin_code": "411001"}'>
            <textarea spellCheck={false} value={form.address} onChange={set("address")} />
          </Field>
        </div>
        <div className="wide">
          <Field label="Business rules (JSON object)" hint='e.g. {"min_order_value": 5000}'>
            <textarea spellCheck={false} value={form.business_rules} onChange={set("business_rules")} />
          </Field>
        </div>
      </div>
      <div className="form-actions">
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? "Saving…" : "Save profile"}
        </button>
      </div>
    </form>
  );
}
