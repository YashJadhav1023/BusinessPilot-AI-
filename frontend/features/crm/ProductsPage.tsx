"use client";

import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field, LoadMore, PageHeader } from "@/components/ui";
import { compact, describeError, qs } from "@/lib/api";
import { useCursorList } from "@/lib/hooks";
import type { Product } from "@/lib/types";
import { ProductPricing } from "./ProductPricing";

const EMPTY_PRODUCT = { sku: "", name: "", description: "", unit: "" };

export function ProductsPage() {
  const api = useApi();
  const [q, setQ] = useState("");
  const [applied, setApplied] = useState({ q: "", active_only: true });
  const list = useCursorList<Product>(`/products${qs({ ...applied, limit: 50 })}`);
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState(EMPTY_PRODUCT);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<Product | null>(null);

  async function onCreate(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const created = await api.post<Product>("/products", compact(form));
      setForm(EMPTY_PRODUCT);
      setSelected(created);
      list.reload();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  async function archive(p: Product) {
    if (!window.confirm(`Archive ${p.name}? It will be hidden from active product lists.`)) return;
    setError(null);
    try {
      await api.del(`/products/${p.id}`);
      if (selected?.id === p.id) setSelected(null);
      list.reload();
    } catch (err) {
      setError(describeError(err));
    }
  }

  return (
    <section>
      <PageHeader title="Products">
        <button type="button" className="btn btn-primary" onClick={() => setShowCreate((s) => !s)}>
          {showCreate ? "Close form" : "New product"}
        </button>
      </PageHeader>
      <ErrorBanner message={error} />

      {showCreate ? (
        <form className="card" onSubmit={onCreate}>
          <h2>New product</h2>
          <div className="form-grid">
            <Field label="Name *">
              <input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </Field>
            <Field label="SKU">
              <input value={form.sku} onChange={(e) => setForm({ ...form, sku: e.target.value })} />
            </Field>
            <Field label="Unit" hint="e.g. kg, piece, box">
              <input value={form.unit} onChange={(e) => setForm({ ...form, unit: e.target.value })} />
            </Field>
            <div className="wide">
              <Field label="Description">
                <textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
              </Field>
            </div>
          </div>
          <div className="form-actions">
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? "Saving…" : "Create product"}
            </button>
          </div>
        </form>
      ) : null}

      <form
        className="filters"
        onSubmit={(e) => {
          e.preventDefault();
          setApplied({ ...applied, q });
        }}
      >
        <Field label="Search">
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} />
        </Field>
        <label className="field">
          <span className="field-label">Active only</span>
          <input
            type="checkbox"
            checked={applied.active_only}
            onChange={(e) => setApplied({ ...applied, active_only: e.target.checked })}
          />
        </label>
        <div className="field">
          <button type="submit" className="btn">
            Search
          </button>
        </div>
      </form>

      <ErrorBanner message={list.error} />
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Name</th>
              <th>SKU</th>
              <th>Unit</th>
              <th>Status</th>
              <th>Actions</th>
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
                  No products yet.
                </td>
              </tr>
            ) : (
              list.items.map((p) => (
                <tr key={p.id}>
                  <td>
                    {p.name}
                    {p.description ? <div className="muted">{p.description}</div> : null}
                  </td>
                  <td>{p.sku}</td>
                  <td>{p.unit}</td>
                  <td>
                    <span className="badge">{p.active ? "active" : "archived"}</span>
                  </td>
                  <td className="actions">
                    <button type="button" className="btn btn-small" onClick={() => setSelected(p)}>
                      Prices &amp; variants
                    </button>
                    {p.active ? (
                      <button type="button" className="btn btn-small btn-danger" onClick={() => void archive(p)}>
                        Archive
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
      <LoadMore hasMore={list.hasMore} loading={list.loadingMore} onClick={() => void list.loadMore()} />

      {selected ? <ProductPricing key={selected.id} product={selected} onClose={() => setSelected(null)} /> : null}
    </section>
  );
}
