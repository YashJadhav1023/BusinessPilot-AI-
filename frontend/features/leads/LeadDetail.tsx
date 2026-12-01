"use client";

import Link from "next/link";
import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field, Notice, PageHeader, formatDate } from "@/components/ui";
import { describeError, emptyToNull } from "@/lib/api";
import { useResource } from "@/lib/hooks";
import { LEAD_STATUSES, type Lead } from "@/lib/types";
import { ActivityPanel } from "./ActivityPanel";
import { AIPanel } from "./AIPanel";
import { ConsentPanel } from "./ConsentPanel";

export function LeadDetail({ id }: { id: string }) {
  const { data: lead, error, loading, setData } = useResource<Lead>(`/leads/${encodeURIComponent(id)}`);

  return (
    <section>
      <PageHeader title={lead?.company_name ?? "Lead"}>
        <Link href="/leads" className="btn">
          Back to leads
        </Link>
      </PageHeader>
      <ErrorBanner message={error} />
      {loading && !lead ? <p className="muted">Loading…</p> : null}
      {lead ? (
        <>
          <LeadEditForm key={lead.updated_at} lead={lead} onSaved={setData} />
          <div className="two-col">
            <AIPanel leadId={lead.id} />
      <ActivityPanel leadId={lead.id} />
            <ConsentPanel leadId={lead.id} />
          </div>
        </>
      ) : null}
    </section>
  );
}

const FIELDS = [
  ["company_name", "Company name"],
  ["contact_name", "Contact name"],
  ["phone", "Phone"],
  ["email", "Email"],
  ["city", "City"],
  ["state", "State"],
  ["pin_code", "PIN code"],
  ["business_type", "Business type"],
  ["source", "Source"],
  ["source_reference", "Source reference"],
] as const;

type FormState = Record<(typeof FIELDS)[number][0] | "notes" | "status", string>;

function toForm(lead: Lead): FormState {
  return {
    company_name: lead.company_name,
    contact_name: lead.contact_name ?? "",
    phone: lead.phone ?? "",
    email: lead.email ?? "",
    city: lead.city ?? "",
    state: lead.state ?? "",
    pin_code: lead.pin_code ?? "",
    business_type: lead.business_type ?? "",
    source: lead.source,
    source_reference: lead.source_reference ?? "",
    notes: lead.notes ?? "",
    status: lead.status,
  };
}

function LeadEditForm({ lead, onSaved }: { lead: Lead; onSaved: (lead: Lead) => void }) {
  const api = useApi();
  const [form, setForm] = useState<FormState>(() => toForm(lead));
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const { company_name, source, status, ...optional } = form;
      const updated = await api.patch<Lead>(`/leads/${lead.id}`, {
        company_name,
        source,
        status,
        ...emptyToNull(optional),
      });
      onSaved(updated);
      setNotice("Saved.");
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card" onSubmit={onSubmit}>
      <h2>Details</h2>
      <p className="muted">
        Score: {lead.score ?? "not scored"} · Created {formatDate(lead.created_at)} · Updated {formatDate(lead.updated_at)}
        {lead.customer_id ? (
          <>
            {" "}
            · <Link href={`/customers/${lead.customer_id}`}>Linked customer</Link>
          </>
        ) : null}
      </p>
      <ErrorBanner message={error} />
      <Notice message={notice} />
      <div className="form-grid">
        <Field label="Status">
          <select value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value })}>
            {LEAD_STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </Field>
        {FIELDS.map(([key, label]) => (
          <Field key={key} label={label}>
            <input
              required={key === "company_name" || key === "source"}
              value={form[key]}
              onChange={(e) => setForm({ ...form, [key]: e.target.value })}
            />
          </Field>
        ))}
        <div className="wide">
          <Field label="Notes">
            <textarea value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
          </Field>
        </div>
      </div>
      <div className="form-actions">
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? "Saving…" : "Save changes"}
        </button>
      </div>
    </form>
  );
}
