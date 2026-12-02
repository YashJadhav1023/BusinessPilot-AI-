"use client";

import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field, PageHeader, formatDate } from "@/components/ui";
import { describeError } from "@/lib/api";
import { useResource } from "@/lib/hooks";

interface Meeting {
  id: string;
  customer_id: string | null;
  lead_id: string | null;
  title: string;
  starts_at: string;
  ends_at: string;
  location_or_link: string | null;
  status: "proposed" | "confirmed" | "cancelled";
  sync_status: string;
  sync_error: string | null;
}

interface Integration {
  provider: string;
  status: string;
}

interface Customer {
  id: string;
  company_name: string;
}

const SYNC_TEXT: Record<string, string> = {
  none: "",
  not_connected: "Not on Google (Google not connected)",
  synced: "On Google Calendar",
  failed: "Google sync failed",
  cancelled: "Removed from Google",
  cancel_failed: "Could not remove from Google",
};

function toIso(local: string): string {
  return new Date(local).toISOString();
}

export function CalendarPage() {
  const api = useApi();
  const params = useSearchParams();
  const meetings = useResource<{ items: Meeting[] }>("/meetings");
  const integrations = useResource<{ items: Integration[] }>("/integrations");
  const customers = useResource<{ items: Customer[] }>("/customers?limit=100");
  const google = (integrations.data?.items ?? []).find((i) => i.provider === "google");
  const [form, setForm] = useState({ customer_id: "", title: "", start: "", minutes: "30", place: "" });
  const [error, setError] = useState<string | null>(params.get("error"));

  async function act(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      meetings.reload();
      integrations.reload();
    } catch (err) {
      setError(describeError(err));
    }
  }

  const connect = () =>
    void act(async () => {
      const r = await api.post<{ authorization_url: string }>("/integrations/google/connect", {});
      window.location.href = r.authorization_url;
    });

  const create = (e: React.FormEvent) => {
    e.preventDefault();
    const start = new Date(form.start);
    const end = new Date(start.getTime() + Number(form.minutes) * 60000);
    void act(() =>
      api.post("/meetings", {
        customer_id: form.customer_id,
        title: form.title,
        starts_at: toIso(form.start),
        ends_at: end.toISOString(),
        ...(form.place ? { location_or_link: form.place } : {}),
      }),
    );
  };

  const confirm = (m: Meeting) => {
    const how = window.prompt(
      `How did the customer confirm "${m.title}"? Type: call, whatsapp, email, in_person or other`,
      "call",
    );
    if (!how) return;
    void act(() => api.post(`/meetings/${m.id}/confirm`, { evidence_channel: how.trim().toLowerCase() }));
  };

  return (
    <section>
      <PageHeader title="Calendar" />
      {params.get("connected") === "google" && <p className="card">Google Calendar connected.</p>}
      <ErrorBanner message={error ?? meetings.error} />

      <div className="card">
        <h2>Google Calendar</h2>
        {google?.status === "connected" ? (
          <p>Connected. Confirmed meetings are added to your Google Calendar with reminders.</p>
        ) : (
          <>
            <p className="muted">
              Connect your Google account. BusinessPilot can then add confirmed meetings and see when you are busy. It
              cannot read your other events&apos; details.
            </p>
            <button type="button" className="btn btn-primary" onClick={connect}>
              Connect Google Calendar
            </button>
          </>
        )}
      </div>

      <form className="card" onSubmit={create}>
        <h2>New meeting</h2>
        <p className="muted">A meeting goes to Google only after you mark that the customer confirmed it.</p>
        <div className="form-grid">
          <Field label="Customer *">
            <select required value={form.customer_id} onChange={(e) => setForm({ ...form, customer_id: e.target.value })}>
              <option value="">Choose…</option>
              {(customers.data?.items ?? []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.company_name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Title *">
            <input required minLength={3} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
          </Field>
          <Field label="Start *">
            <input required type="datetime-local" value={form.start} onChange={(e) => setForm({ ...form, start: e.target.value })} />
          </Field>
          <Field label="Minutes">
            <input type="number" min={5} max={720} value={form.minutes} onChange={(e) => setForm({ ...form, minutes: e.target.value })} />
          </Field>
          <Field label="Place or link">
            <input value={form.place} onChange={(e) => setForm({ ...form, place: e.target.value })} />
          </Field>
        </div>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary">
            Add meeting
          </button>
        </div>
      </form>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>When</th>
              <th>Title</th>
              <th>Status</th>
              <th>Google</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {(meetings.data?.items ?? []).map((m) => (
              <tr key={m.id}>
                <td>{formatDate(m.starts_at)}</td>
                <td>
                  {m.title}
                  {m.location_or_link && <div className="muted">{m.location_or_link}</div>}
                </td>
                <td>{m.status}</td>
                <td>
                  {SYNC_TEXT[m.sync_status] ?? m.sync_status}
                  {m.sync_error && <div className="muted">{m.sync_error}</div>}
                </td>
                <td>
                  {m.status === "proposed" && (
                    <button type="button" className="btn btn-small btn-primary" onClick={() => confirm(m)}>
                      Customer confirmed
                    </button>
                  )}{" "}
                  {m.status === "confirmed" && m.sync_status === "failed" && (
                    <button type="button" className="btn btn-small" onClick={() => void act(() => api.post(`/meetings/${m.id}/sync`, {}))}>
                      Retry Google
                    </button>
                  )}{" "}
                  {m.status !== "cancelled" && (
                    <button
                      type="button"
                      className="btn btn-small btn-danger"
                      onClick={() => {
                        if (window.confirm(`Cancel "${m.title}"?`)) void act(() => api.post(`/meetings/${m.id}/cancel`, {}));
                      }}
                    >
                      Cancel
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
