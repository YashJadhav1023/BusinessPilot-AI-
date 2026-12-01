"use client";

import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field, PageHeader } from "@/components/ui";
import { describeError } from "@/lib/api";
import { useResource } from "@/lib/hooks";

interface EnquiryForm {
  id: string;
  name: string;
  public_url: string;
  embed_html: string;
  thank_you_url: string | null;
  active: boolean;
  submissions: number;
}

export function EnquiryFormsPage() {
  const api = useApi();
  const { data, error, reload } = useResource<{ items: EnquiryForm[] }>("/enquiry-forms");
  const [name, setName] = useState("Website");
  const [thanks, setThanks] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  async function act(fn: () => Promise<unknown>) {
    setFormError(null);
    try {
      await fn();
      reload();
    } catch (err) {
      setFormError(describeError(err));
    }
  }

  return (
    <section>
      <PageHeader title="Website enquiry form" />
      <p className="muted">
        Free lead source. Share the link (WhatsApp status, Google Business profile, visiting card QR) or paste the HTML
        into your website. Every enquiry becomes a lead here. Consent is recorded only when the visitor ticks the box.
      </p>
      <ErrorBanner message={formError ?? error} />

      <form
        className="card"
        onSubmit={(e) => {
          e.preventDefault();
          void act(() => api.post("/enquiry-forms", { name, ...(thanks ? { thank_you_url: thanks } : {}) }));
        }}
      >
        <h2>Create a form</h2>
        <div className="form-grid">
          <Field label="Name *">
            <input required value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Thank-you page on your site (optional)">
            <input type="url" placeholder="https://" value={thanks} onChange={(e) => setThanks(e.target.value)} />
          </Field>
        </div>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary">
            Create form
          </button>
        </div>
      </form>

      {(data?.items ?? []).map((f) => (
        <div className="card" key={f.id}>
          <h2>
            {f.name} {!f.active && <span className="muted">(off)</span>}
          </h2>
          <p>{f.submissions} enquiries received</p>
          <Field label="Link to share">
            <input readOnly value={f.public_url} onFocus={(e) => e.target.select()} />
          </Field>
          <Field label="HTML to paste into your website">
            <textarea readOnly rows={6} value={f.embed_html} onFocus={(e) => e.target.select()} />
          </Field>
          <div className="form-actions">
            <a className="btn" href={f.public_url} target="_blank" rel="noreferrer">
              Open form
            </a>
            <button
              type="button"
              className={f.active ? "btn btn-danger" : "btn"}
              onClick={() => void act(() => api.patch(`/enquiry-forms/${f.id}`, { active: !f.active }))}
            >
              {f.active ? "Turn off" : "Turn on"}
            </button>
          </div>
        </div>
      ))}
    </section>
  );
}
