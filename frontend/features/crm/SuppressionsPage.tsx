"use client";

import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field, PageHeader, formatDate } from "@/components/ui";
import { asItems, compact, describeError } from "@/lib/api";
import { useResource } from "@/lib/hooks";
import { SUPPRESSION_CHANNELS, type Suppression } from "@/lib/types";

const EMPTY = {
  channel: "all" as Suppression["channel"],
  value_type: "phone" as Suppression["value_type"],
  value: "",
  reason: "",
};

export function SuppressionsPage() {
  const api = useApi();
  const { data, error, loading, reload } = useResource<Suppression[] | { items: Suppression[] }>("/suppressions");
  const items = asItems(data);
  const [form, setForm] = useState(EMPTY);
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setFormError(null);
    setBusy(true);
    try {
      await api.post("/suppressions", compact(form));
      setForm(EMPTY);
      reload();
    } catch (err) {
      setFormError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  async function remove(s: Suppression) {
    if (!window.confirm(`Remove the suppression for ${s.value}? Outreach to it will be allowed again.`)) return;
    setFormError(null);
    try {
      await api.del(`/suppressions/${s.id}`);
      reload();
    } catch (err) {
      setFormError(describeError(err));
    }
  }

  return (
    <section>
      <PageHeader title="Suppression list" />
      <p className="muted">Phone numbers and email addresses here are never contacted on the chosen channel.</p>
      <form className="card" onSubmit={onSubmit}>
        <h2>Add suppression</h2>
        <ErrorBanner message={formError} />
        <div className="form-grid">
          <Field label="Channel">
            <select
              value={form.channel}
              onChange={(e) => setForm({ ...form, channel: e.target.value as Suppression["channel"] })}
            >
              {SUPPRESSION_CHANNELS.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Type">
            <select
              value={form.value_type}
              onChange={(e) => setForm({ ...form, value_type: e.target.value as Suppression["value_type"] })}
            >
              <option value="phone">phone</option>
              <option value="email">email</option>
            </select>
          </Field>
          <Field label="Value *">
            <input
              required
              type={form.value_type === "email" ? "email" : "tel"}
              value={form.value}
              onChange={(e) => setForm({ ...form, value: e.target.value })}
            />
          </Field>
          <Field label="Reason">
            <input value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} />
          </Field>
        </div>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={busy}>
            Add
          </button>
        </div>
      </form>

      <ErrorBanner message={error} />
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Value</th>
              <th>Type</th>
              <th>Channel</th>
              <th>Reason</th>
              <th>Added</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {loading && !data ? (
              <tr>
                <td colSpan={6} className="muted">
                  Loading…
                </td>
              </tr>
            ) : items.length === 0 ? (
              <tr>
                <td colSpan={6} className="muted">
                  Nothing suppressed.
                </td>
              </tr>
            ) : (
              items.map((s) => (
                <tr key={s.id}>
                  <td>{s.value}</td>
                  <td>{s.value_type}</td>
                  <td>{s.channel}</td>
                  <td>{s.reason}</td>
                  <td>{formatDate(s.created_at)}</td>
                  <td>
                    <button type="button" className="btn btn-small btn-danger" onClick={() => void remove(s)}>
                      Remove
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
