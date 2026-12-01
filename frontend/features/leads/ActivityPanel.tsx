"use client";

import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field, formatDate } from "@/components/ui";
import { asItems, describeError, qs } from "@/lib/api";
import { useResource } from "@/lib/hooks";
import { ACTIVITY_TYPES, type Activity } from "@/lib/types";

export function ActivityPanel({ leadId }: { leadId: string }) {
  const api = useApi();
  const { data, error, loading, reload } = useResource<Activity[] | { items: Activity[] }>(
    `/activities${qs({ lead_id: leadId })}`,
  );
  const [type, setType] = useState<Activity["activity_type"]>("note");
  const [summary, setSummary] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const items = [...asItems(data)].sort((a, b) => b.created_at.localeCompare(a.created_at));

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setFormError(null);
    setBusy(true);
    try {
      await api.post("/activities", { lead_id: leadId, activity_type: type, summary });
      setSummary("");
      reload();
    } catch (err) {
      setFormError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card">
      <h2>Activity</h2>
      <form onSubmit={onSubmit}>
        <ErrorBanner message={formError} />
        <div className="form-grid">
          <Field label="Type">
            <select value={type} onChange={(e) => setType(e.target.value as Activity["activity_type"])}>
              {ACTIVITY_TYPES.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </Field>
          <div className="wide">
            <Field label="Summary">
              <textarea required value={summary} onChange={(e) => setSummary(e.target.value)} />
            </Field>
          </div>
        </div>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={busy}>
            Add activity
          </button>
        </div>
      </form>
      <ErrorBanner message={error} />
      {loading && !data ? <p className="muted">Loading…</p> : null}
      {!loading && items.length === 0 ? <p className="muted">No activity yet.</p> : null}
      <ul className="timeline">
        {items.map((a) => (
          <li key={a.id}>
            <span className="badge">{a.activity_type}</span> <span className="muted">{formatDate(a.created_at)}</span>
            <div>{a.summary}</div>
          </li>
        ))}
      </ul>
    </div>
  );
}
