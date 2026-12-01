"use client";

import Link from "next/link";
import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field, LoadMore, PageHeader } from "@/components/ui";
import { describeError, qs } from "@/lib/api";
import { useCursorList } from "@/lib/hooks";
import { LEAD_STATUSES, type Lead, type LeadStatus } from "@/lib/types";
import { LeadCreateForm } from "./LeadCreateForm";

interface Filters {
  status: string;
  q: string;
  city: string;
  source: string;
}

export function LeadsList({ initialStatus }: { initialStatus: string }) {
  const api = useApi();
  const start: Filters = {
    status: (LEAD_STATUSES as readonly string[]).includes(initialStatus) ? initialStatus : "",
    q: "",
    city: "",
    source: "",
  };
  const [draft, setDraft] = useState<Filters>(start);
  const [applied, setApplied] = useState<Filters>(start);
  const [showCreate, setShowCreate] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [savingId, setSavingId] = useState<string | null>(null);

  const list = useCursorList<Lead>(`/leads${qs({ ...applied, limit: 50 })}`);

  async function changeStatus(lead: Lead, status: LeadStatus) {
    setActionError(null);
    setSavingId(lead.id);
    try {
      const updated = await api.patch<Lead>(`/leads/${lead.id}`, { status });
      list.replaceItem(lead.id, updated);
    } catch (err) {
      setActionError(describeError(err));
    } finally {
      setSavingId(null);
    }
  }

  async function exportCsv() {
    setActionError(null);
    try {
      await api.download(`/leads/export${qs({ status: applied.status })}`, "leads.csv");
    } catch (err) {
      setActionError(describeError(err));
    }
  }

  return (
    <section>
      <PageHeader title="Leads">
        <button type="button" className="btn" onClick={() => void exportCsv()}>
          Export CSV
        </button>
        <Link href="/leads/import" className="btn">
          Import CSV
        </Link>
        <button type="button" className="btn btn-primary" onClick={() => setShowCreate((s) => !s)}>
          {showCreate ? "Close form" : "New lead"}
        </button>
      </PageHeader>

      {showCreate ? <LeadCreateForm onCreated={list.reload} /> : null}

      <form
        className="filters"
        onSubmit={(e) => {
          e.preventDefault();
          setApplied(draft);
        }}
      >
        <Field label="Status">
          <select
            value={draft.status}
            onChange={(e) => {
              const next = { ...draft, status: e.target.value };
              setDraft(next);
              setApplied(next);
            }}
          >
            <option value="">All</option>
            {LEAD_STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Search">
          <input type="search" value={draft.q} onChange={(e) => setDraft({ ...draft, q: e.target.value })} />
        </Field>
        <Field label="City">
          <input value={draft.city} onChange={(e) => setDraft({ ...draft, city: e.target.value })} />
        </Field>
        <Field label="Source">
          <input value={draft.source} onChange={(e) => setDraft({ ...draft, source: e.target.value })} />
        </Field>
        <div className="field">
          <button type="submit" className="btn">
            Apply filters
          </button>
        </div>
      </form>

      <ErrorBanner message={actionError ?? list.error} />

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Company</th>
              <th>Contact</th>
              <th>City</th>
              <th>Source</th>
              <th>Score</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {list.loading ? (
              <tr>
                <td colSpan={6} className="muted">
                  Loading…
                </td>
              </tr>
            ) : list.items.length === 0 ? (
              <tr>
                <td colSpan={6} className="muted">
                  No leads match these filters.
                </td>
              </tr>
            ) : (
              list.items.map((lead) => (
                <tr key={lead.id}>
                  <td>
                    <Link href={`/leads/${lead.id}`}>{lead.company_name}</Link>
                  </td>
                  <td>
                    {lead.contact_name}
                    {lead.phone ? <div className="muted">{lead.phone}</div> : null}
                  </td>
                  <td>{lead.city}</td>
                  <td>{lead.source}</td>
                  <td>{lead.score ?? ""}</td>
                  <td>
                    <select
                      aria-label={`Status for ${lead.company_name}`}
                      value={lead.status}
                      disabled={savingId === lead.id}
                      onChange={(e) => void changeStatus(lead, e.target.value as LeadStatus)}
                    >
                      {LEAD_STATUSES.map((s) => (
                        <option key={s} value={s}>
                          {s}
                        </option>
                      ))}
                    </select>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
      <LoadMore hasMore={list.hasMore} loading={list.loadingMore} onClick={() => void list.loadMore()} />
    </section>
  );
}
