"use client";

import Link from "next/link";
import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field, Notice, PageHeader } from "@/components/ui";
import { asItems, compact, describeError, emptyToNull } from "@/lib/api";
import { useResource } from "@/lib/hooks";
import type { Contact, Customer } from "@/lib/types";
import { CustomerFormFields } from "./CustomerFormFields";
import { customerToForm } from "./customerFields";

export function CustomerDetail({ id }: { id: string }) {
  const { data: customer, error, loading, setData } = useResource<Customer>(`/customers/${encodeURIComponent(id)}`);

  return (
    <section>
      <PageHeader title={customer?.company_name ?? "Customer"}>
        <Link href="/customers" className="btn">
          Back to customers
        </Link>
      </PageHeader>
      <ErrorBanner message={error} />
      {loading && !customer ? <p className="muted">Loading…</p> : null}
      {customer ? (
        <>
          <CustomerEditForm key={customer.updated_at} customer={customer} onSaved={setData} />
          <ContactsPanel customerId={customer.id} />
        </>
      ) : null}
    </section>
  );
}

function CustomerEditForm({ customer, onSaved }: { customer: Customer; onSaved: (c: Customer) => void }) {
  const api = useApi();
  const [form, setForm] = useState(() => customerToForm(customer));
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const { company_name, ...optional } = form;
      onSaved(await api.patch<Customer>(`/customers/${customer.id}`, { company_name, ...emptyToNull(optional) }));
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
      <ErrorBanner message={error} />
      <Notice message={notice} />
      <CustomerFormFields form={form} onChange={setForm} />
      <div className="form-actions">
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? "Saving…" : "Save changes"}
        </button>
      </div>
    </form>
  );
}

const EMPTY_CONTACT = { name: "", role_title: "", phone: "", email: "", notes: "", is_primary: false };

function ContactsPanel({ customerId }: { customerId: string }) {
  const api = useApi();
  const path = `/customers/${customerId}/contacts`;
  const { data, error, loading, reload } = useResource<Contact[] | { items: Contact[] }>(path);
  const [form, setForm] = useState(EMPTY_CONTACT);
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const contacts = asItems(data);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setFormError(null);
    setBusy(true);
    try {
      await api.post(path, compact(form));
      setForm(EMPTY_CONTACT);
      reload();
    } catch (err) {
      setFormError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card">
      <h2>Contacts</h2>
      <ErrorBanner message={error} />
      {loading && !data ? <p className="muted">Loading…</p> : null}
      {contacts.length > 0 ? (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Role</th>
                <th>Phone</th>
                <th>Email</th>
                <th>Notes</th>
              </tr>
            </thead>
            <tbody>
              {contacts.map((c) => (
                <tr key={c.id}>
                  <td>
                    {c.name} {c.is_primary ? <span className="badge">primary</span> : null}
                  </td>
                  <td>{c.role_title}</td>
                  <td>{c.phone}</td>
                  <td>{c.email}</td>
                  <td>{c.notes}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : !loading ? (
        <p className="muted">No contacts yet.</p>
      ) : null}

      <form onSubmit={onSubmit}>
        <h2>Add contact</h2>
        <ErrorBanner message={formError} />
        <div className="form-grid">
          <Field label="Name *">
            <input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </Field>
          <Field label="Role / title">
            <input value={form.role_title} onChange={(e) => setForm({ ...form, role_title: e.target.value })} />
          </Field>
          <Field label="Phone">
            <input type="tel" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} />
          </Field>
          <Field label="Email">
            <input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
          </Field>
          <Field label="Notes">
            <input value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
          </Field>
          <label className="field">
            <span className="field-label">Primary contact</span>
            <input
              type="checkbox"
              checked={form.is_primary}
              onChange={(e) => setForm({ ...form, is_primary: e.target.checked })}
            />
          </label>
        </div>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={busy}>
            Add contact
          </button>
        </div>
      </form>
    </div>
  );
}
