"use client";

import Link from "next/link";
import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field, LoadMore, Notice, PageHeader } from "@/components/ui";
import { compact, describeError, qs } from "@/lib/api";
import { useCursorList } from "@/lib/hooks";
import type { Customer } from "@/lib/types";
import { CustomerFormFields } from "./CustomerFormFields";
import { EMPTY_CUSTOMER } from "./customerFields";

const EMPTY_FILTERS = { q: "", city: "", business_type: "" };

export function CustomersList() {
  const api = useApi();
  const [draft, setDraft] = useState(EMPTY_FILTERS);
  const [applied, setApplied] = useState(EMPTY_FILTERS);
  const list = useCursorList<Customer>(`/customers${qs({ ...applied, limit: 50 })}`);
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState(EMPTY_CUSTOMER);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onCreate(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const created = await api.post<Customer>("/customers", compact(form));
      setForm(EMPTY_CUSTOMER);
      setNotice(`Created ${created.company_name}.`);
      list.reload();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  async function exportCsv() {
    setError(null);
    try {
      await api.download("/customers/export", "customers.csv");
    } catch (err) {
      setError(describeError(err));
    }
  }

  return (
    <section>
      <PageHeader title="Customers">
        <button type="button" className="btn" onClick={() => void exportCsv()}>
          Export CSV
        </button>
        <button type="button" className="btn btn-primary" onClick={() => setShowCreate((s) => !s)}>
          {showCreate ? "Close form" : "New customer"}
        </button>
      </PageHeader>
      <ErrorBanner message={error} />
      <Notice message={notice} />

      {showCreate ? (
        <form className="card" onSubmit={onCreate}>
          <h2>New customer</h2>
          <CustomerFormFields form={form} onChange={setForm} />
          <div className="form-actions">
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? "Saving…" : "Create customer"}
            </button>
          </div>
        </form>
      ) : null}

      <form
        className="filters"
        onSubmit={(e) => {
          e.preventDefault();
          setApplied(draft);
        }}
      >
        <Field label="Search">
          <input type="search" value={draft.q} onChange={(e) => setDraft({ ...draft, q: e.target.value })} />
        </Field>
        <Field label="City">
          <input value={draft.city} onChange={(e) => setDraft({ ...draft, city: e.target.value })} />
        </Field>
        <Field label="Business type">
          <input value={draft.business_type} onChange={(e) => setDraft({ ...draft, business_type: e.target.value })} />
        </Field>
        <div className="field">
          <button type="submit" className="btn">
            Apply filters
          </button>
        </div>
      </form>

      <ErrorBanner message={list.error} />
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Company</th>
              <th>Contact</th>
              <th>Phone</th>
              <th>City</th>
              <th>Business type</th>
            </tr>
          </thead>
          <tbody>
            {list.loading ? (
              <tr>
                <td colSpan={5} className="muted">
                  Loading…
                </td>
              </tr>
            ) : list.items.length === 0 ? (
              <tr>
                <td colSpan={5} className="muted">
                  No customers found.
                </td>
              </tr>
            ) : (
              list.items.map((c) => (
                <tr key={c.id}>
                  <td>
                    <Link href={`/customers/${c.id}`}>{c.company_name}</Link>
                  </td>
                  <td>{c.contact_name}</td>
                  <td>{c.phone}</td>
                  <td>{c.city}</td>
                  <td>{c.business_type}</td>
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
