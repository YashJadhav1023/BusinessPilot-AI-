"use client";

import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field, formatDate } from "@/components/ui";
import { asItems, compact, describeError, qs } from "@/lib/api";
import { useResource } from "@/lib/hooks";
import { CONSENT_CHANNELS, CONSENT_STATUSES, type Consent } from "@/lib/types";

const EMPTY = {
  channel: "whatsapp" as Consent["channel"],
  purpose: "",
  status: "granted" as Consent["status"],
  evidence_source: "",
  evidence_reference: "",
};

export function ConsentPanel({ leadId }: { leadId: string }) {
  const api = useApi();
  const { data, error, loading, reload } = useResource<Consent[] | { items: Consent[] }>(
    `/consents${qs({ lead_id: leadId })}`,
  );
  const [form, setForm] = useState(EMPTY);
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const items = asItems(data);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setFormError(null);
    setBusy(true);
    try {
      await api.post("/consents", { lead_id: leadId, ...compact(form) });
      setForm(EMPTY);
      reload();
    } catch (err) {
      setFormError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  async function withdraw(id: string) {
    setFormError(null);
    try {
      await api.post(`/consents/${id}/withdraw`);
      reload();
    } catch (err) {
      setFormError(describeError(err));
    }
  }

  return (
    <div className="card">
      <h2>Consent records</h2>
      <form onSubmit={onSubmit}>
        <ErrorBanner message={formError} />
        <div className="form-grid">
          <Field label="Channel">
            <select
              value={form.channel}
              onChange={(e) => setForm({ ...form, channel: e.target.value as Consent["channel"] })}
            >
              {CONSENT_CHANNELS.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Status">
            <select
              value={form.status}
              onChange={(e) => setForm({ ...form, status: e.target.value as Consent["status"] })}
            >
              {CONSENT_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Purpose">
            <input required value={form.purpose} onChange={(e) => setForm({ ...form, purpose: e.target.value })} />
          </Field>
          <Field label="Evidence source">
            <input value={form.evidence_source} onChange={(e) => setForm({ ...form, evidence_source: e.target.value })} />
          </Field>
          <Field label="Evidence reference">
            <input
              value={form.evidence_reference}
              onChange={(e) => setForm({ ...form, evidence_reference: e.target.value })}
            />
          </Field>
        </div>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={busy}>
            Record consent
          </button>
        </div>
      </form>
      <ErrorBanner message={error} />
      {loading && !data ? <p className="muted">Loading…</p> : null}
      {!loading && items.length === 0 ? <p className="muted">No consent records.</p> : null}
      <ul className="timeline">
        {items.map((c) => (
          <li key={c.id}>
            <span className="badge">{c.channel}</span> <span className="badge">{c.status}</span>{" "}
            <span className="muted">{formatDate(c.created_at)}</span>
            <div>{c.purpose}</div>
            {c.evidence_source || c.evidence_reference ? (
              <div className="muted">
                Evidence: {[c.evidence_source, c.evidence_reference].filter(Boolean).join(" / ")}
              </div>
            ) : null}
            {c.status === "granted" ? (
              <button type="button" className="btn btn-small btn-danger" onClick={() => void withdraw(c.id)}>
                Withdraw
              </button>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
