"use client";

import Link from "next/link";
import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field } from "@/components/ui";
import { compact, describeError } from "@/lib/api";
import type { LeadCreateResult } from "@/lib/types";

const EMPTY = {
  company_name: "",
  source: "manual",
  contact_name: "",
  phone: "",
  email: "",
  city: "",
  state: "",
  pin_code: "",
  business_type: "",
  source_reference: "",
  notes: "",
};

const MATCH_LABEL: Record<string, string> = {
  phone: "phone number",
  email: "email address",
  source_reference: "source reference",
  company_city: "company name and city",
};

export function LeadCreateForm({ onCreated }: { onCreated: () => void }) {
  const api = useApi();
  const [form, setForm] = useState(EMPTY);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<LeadCreateResult | null>(null);

  const set = (k: keyof typeof EMPTY) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setResult(null);
    setBusy(true);
    try {
      const res = await api.post<LeadCreateResult>("/leads", compact(form));
      setResult(res);
      if (!res.dedupe.is_duplicate) {
        setForm(EMPTY);
        onCreated();
      }
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card" onSubmit={onSubmit}>
      <h2>New lead</h2>
      <ErrorBanner message={error} />
      {result ? (
        result.dedupe.is_duplicate ? (
          <p className="alert alert-info" role="status">
            Not created: a lead with the same {MATCH_LABEL[result.dedupe.matched_on ?? ""] ?? "details"} already
            exists.{" "}
            <Link href={`/leads/${result.dedupe.existing_lead_id ?? result.lead.id}`}>Open the existing lead</Link>
          </p>
        ) : (
          <p className="alert alert-info" role="status">
            Lead created. <Link href={`/leads/${result.lead.id}`}>Open {result.lead.company_name}</Link>
          </p>
        )
      ) : null}
      <div className="form-grid">
        <Field label="Company name *">
          <input required value={form.company_name} onChange={set("company_name")} />
        </Field>
        <Field label="Source *">
          <input required value={form.source} onChange={set("source")} />
        </Field>
        <Field label="Contact name">
          <input value={form.contact_name} onChange={set("contact_name")} />
        </Field>
        <Field label="Phone">
          <input type="tel" value={form.phone} onChange={set("phone")} />
        </Field>
        <Field label="Email">
          <input type="email" value={form.email} onChange={set("email")} />
        </Field>
        <Field label="City">
          <input value={form.city} onChange={set("city")} />
        </Field>
        <Field label="State">
          <input value={form.state} onChange={set("state")} />
        </Field>
        <Field label="PIN code">
          <input inputMode="numeric" pattern="\d{6}" title="6-digit PIN code" value={form.pin_code} onChange={set("pin_code")} />
        </Field>
        <Field label="Business type">
          <input value={form.business_type} onChange={set("business_type")} />
        </Field>
        <Field label="Source reference">
          <input value={form.source_reference} onChange={set("source_reference")} />
        </Field>
        <div className="wide">
          <Field label="Notes">
            <textarea value={form.notes} onChange={set("notes")} />
          </Field>
        </div>
      </div>
      <div className="form-actions">
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? "Saving…" : "Create lead"}
        </button>
      </div>
    </form>
  );
}
