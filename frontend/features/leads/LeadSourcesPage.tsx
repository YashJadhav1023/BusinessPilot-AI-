"use client";

import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field, PageHeader, formatDate } from "@/components/ui";
import { describeError } from "@/lib/api";
import { useResource } from "@/lib/hooks";

interface Integration {
  id: string;
  provider: "indiamart" | "tradeindia";
  label: string;
  support: string;
  status: string;
  last_synced_at: string | null;
  last_error: string | null;
}

interface SyncResult {
  status: string;
  fetched: number;
  created: number;
  duplicates: number;
  skipped: number;
  message: string | null;
}

export function LeadSourcesPage() {
  const api = useApi();
  const { data, error, reload } = useResource<{ items: Integration[] }>("/integrations");
  const items = data?.items ?? [];
  const [crmKey, setCrmKey] = useState("");
  const [ti, setTi] = useState({ user_id: "", profile_id: "", api_key: "" });
  const [message, setMessage] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(action: () => Promise<void>) {
    setFormError(null);
    setMessage(null);
    setBusy(true);
    try {
      await action();
      reload();
    } catch (err) {
      setFormError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  const connectIndiaMart = (e: React.FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await api.post("/integrations/indiamart", { crm_key: crmKey });
      setCrmKey("");
      setMessage("IndiaMART connected. New enquiries are pulled every 5 minutes.");
    });
  };

  const connectTradeIndia = (e: React.FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await api.post("/integrations/tradeindia", ti);
      setTi({ user_id: "", profile_id: "", api_key: "" });
      setMessage("TradeIndia connected.");
    });
  };

  const syncNow = (i: Integration) =>
    void run(async () => {
      const r = await api.post<SyncResult>(`/integrations/${i.id}/sync`, {});
      setMessage(
        r.status === "succeeded"
          ? `${i.label}: ${r.created} new leads, ${r.duplicates} already known, ${r.skipped} unusable.`
          : `${i.label}: ${r.message ?? r.status}`,
      );
    });

  const disconnect = (i: Integration) => {
    if (!window.confirm(`Disconnect ${i.label}? The stored key is deleted.`)) return;
    void run(async () => {
      await api.del(`/integrations/${i.id}`);
    });
  };

  return (
    <section>
      <PageHeader title="Lead sources" />
      <p className="muted">
        Connect your own marketplace seller accounts. Every enquiry and buy-lead your account receives
        becomes a lead here automatically, without duplicates. Keys are stored encrypted and are never shown again.
      </p>
      <ErrorBanner message={formError ?? error} />
      {message && <p className="card">{message}</p>}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Source</th>
              <th>Status</th>
              <th>Last sync</th>
              <th>Note</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {items.length === 0 ? (
              <tr>
                <td colSpan={5} className="muted">
                  No lead source connected yet.
                </td>
              </tr>
            ) : (
              items.map((i) => (
                <tr key={i.id}>
                  <td>
                    {i.label}
                    <div className="muted">{i.support}</div>
                  </td>
                  <td>{i.status}</td>
                  <td>{i.last_synced_at ? formatDate(i.last_synced_at) : "never"}</td>
                  <td>{i.last_error}</td>
                  <td>
                    {i.status === "connected" && (
                      <button type="button" className="btn btn-small" disabled={busy} onClick={() => syncNow(i)}>
                        Sync now
                      </button>
                    )}{" "}
                    {i.status !== "revoked" && (
                      <button type="button" className="btn btn-small btn-danger" onClick={() => disconnect(i)}>
                        Disconnect
                      </button>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      <form className="card" onSubmit={connectIndiaMart}>
        <h2>Connect IndiaMART</h2>
        <p className="muted">
          Needs a paid IndiaMART seller account. Get the key from IndiaMART Lead Manager → Import/Export Leads →
          Pull API (seller.indiamart.com/leadmanager/crmapi).
        </p>
        <Field label="CRM key *">
          <input required type="password" autoComplete="off" value={crmKey} onChange={(e) => setCrmKey(e.target.value)} />
        </Field>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={busy}>
            Connect IndiaMART
          </button>
        </div>
      </form>

      <form className="card" onSubmit={connectTradeIndia}>
        <h2>Connect TradeIndia</h2>
        <p className="muted">
          From TradeIndia: Dashboard → Inquiries &amp; Contacts → My Inquiry API. Support is limited until tested with a
          real account.
        </p>
        <div className="form-grid">
          <Field label="User ID *">
            <input required value={ti.user_id} onChange={(e) => setTi({ ...ti, user_id: e.target.value })} />
          </Field>
          <Field label="Profile ID *">
            <input required value={ti.profile_id} onChange={(e) => setTi({ ...ti, profile_id: e.target.value })} />
          </Field>
          <Field label="Key *">
            <input
              required
              type="password"
              autoComplete="off"
              value={ti.api_key}
              onChange={(e) => setTi({ ...ti, api_key: e.target.value })}
            />
          </Field>
        </div>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={busy}>
            Connect TradeIndia
          </button>
        </div>
      </form>
    </section>
  );
}
