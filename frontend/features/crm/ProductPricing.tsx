"use client";

import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field } from "@/components/ui";
import { asItems, compact, describeError } from "@/lib/api";
import { useResource } from "@/lib/hooks";
import type { PriceTier, Product, Variant } from "@/lib/types";

const EMPTY_PRICE = { variant_id: "", min_quantity: "1", max_quantity: "", unit_price: "", currency: "INR" };
const EMPTY_VARIANT = { sku: "", name: "" };

export function ProductPricing({ product, onClose }: { product: Product; onClose: () => void }) {
  const api = useApi();
  const base = `/products/${product.id}`;
  const prices = useResource<{ items: PriceTier[] }>(`${base}/prices`);
  const variants = useResource<Variant[] | { items: Variant[] }>(`${base}/variants`);
  const variantList = asItems(variants.data);
  const [price, setPrice] = useState(EMPTY_PRICE);
  const [variant, setVariant] = useState(EMPTY_VARIANT);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(fn: () => Promise<void>) {
    setError(null);
    setBusy(true);
    try {
      await fn();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  const variantName = (id: string | null) => (id ? (variantList.find((v) => v.id === id)?.name ?? id) : "All");

  return (
    <div className="card">
      <div className="page-header">
        <h2>{product.name}: prices and variants</h2>
        <button type="button" className="btn" onClick={onClose}>
          Close
        </button>
      </div>
      <ErrorBanner message={error ?? prices.error ?? variants.error} />

      <h2>Price tiers</h2>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Variant</th>
              <th>Min qty</th>
              <th>Max qty</th>
              <th>Unit price</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {(prices.data?.items ?? []).map((t) => (
              <tr key={t.id}>
                <td>{variantName(t.variant_id)}</td>
                <td>{t.min_quantity}</td>
                <td>{t.max_quantity ?? "no limit"}</td>
                <td>
                  {t.unit_price} {t.currency}
                </td>
                <td>
                  <button
                    type="button"
                    className="btn btn-small btn-danger"
                    disabled={busy}
                    onClick={() =>
                      void run(async () => {
                        await api.del(`${base}/prices/${t.id}`);
                        prices.reload();
                      })
                    }
                  >
                    Remove
                  </button>
                </td>
              </tr>
            ))}
            {!prices.loading && (prices.data?.items ?? []).length === 0 ? (
              <tr>
                <td colSpan={5} className="muted">
                  No price tiers.
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            await api.post(`${base}/prices`, compact(price));
            setPrice(EMPTY_PRICE);
            prices.reload();
          });
        }}
      >
        <div className="form-grid">
          <Field label="Variant">
            <select value={price.variant_id} onChange={(e) => setPrice({ ...price, variant_id: e.target.value })}>
              <option value="">All variants</option>
              {variantList.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Min quantity *">
            <input
              required
              inputMode="decimal"
              value={price.min_quantity}
              onChange={(e) => setPrice({ ...price, min_quantity: e.target.value })}
            />
          </Field>
          <Field label="Max quantity">
            <input
              inputMode="decimal"
              value={price.max_quantity}
              onChange={(e) => setPrice({ ...price, max_quantity: e.target.value })}
            />
          </Field>
          <Field label="Unit price *">
            <input
              required
              inputMode="decimal"
              value={price.unit_price}
              onChange={(e) => setPrice({ ...price, unit_price: e.target.value })}
            />
          </Field>
          <Field label="Currency">
            <input value={price.currency} onChange={(e) => setPrice({ ...price, currency: e.target.value })} />
          </Field>
        </div>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={busy}>
            Add price tier
          </button>
        </div>
      </form>

      <h2>Variants</h2>
      {variantList.length === 0 && !variants.loading ? <p className="muted">No variants.</p> : null}
      <ul className="timeline">
        {variantList.map((v) => (
          <VariantRow key={v.id} productBase={base} variant={v} onSaved={variants.reload} />
        ))}
      </ul>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            await api.post(`${base}/variants`, compact(variant));
            setVariant(EMPTY_VARIANT);
            variants.reload();
          });
        }}
      >
        <div className="form-grid">
          <Field label="Variant name *">
            <input required value={variant.name} onChange={(e) => setVariant({ ...variant, name: e.target.value })} />
          </Field>
          <Field label="SKU">
            <input value={variant.sku} onChange={(e) => setVariant({ ...variant, sku: e.target.value })} />
          </Field>
        </div>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={busy}>
            Add variant
          </button>
        </div>
      </form>
    </div>
  );
}

function VariantRow({ productBase, variant, onSaved }: { productBase: string; variant: Variant; onSaved: () => void }) {
  const api = useApi();
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(variant.name);
  const [sku, setSku] = useState(variant.sku ?? "");
  const [error, setError] = useState<string | null>(null);

  if (!editing) {
    return (
      <li>
        {variant.name} {variant.sku ? <span className="muted">({variant.sku})</span> : null}{" "}
        <button type="button" className="btn btn-small" onClick={() => setEditing(true)}>
          Edit
        </button>
      </li>
    );
  }

  return (
    <li>
      <ErrorBanner message={error} />
      <form
        className="form-grid"
        onSubmit={async (e) => {
          e.preventDefault();
          setError(null);
          try {
            await api.patch(`${productBase}/variants/${variant.id}`, { name, sku: sku || null });
            setEditing(false);
            onSaved();
          } catch (err) {
            setError(describeError(err));
          }
        }}
      >
        <Field label="Name">
          <input required value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="SKU">
          <input value={sku} onChange={(e) => setSku(e.target.value)} />
        </Field>
        <div className="actions">
          <button type="submit" className="btn btn-primary btn-small">
            Save
          </button>
          <button type="button" className="btn btn-small" onClick={() => setEditing(false)}>
            Cancel
          </button>
        </div>
      </form>
    </li>
  );
}
