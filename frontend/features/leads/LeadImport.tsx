"use client";

import { useEffect, useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner, Field, PageHeader, formatDate } from "@/components/ui";
import { describeError } from "@/lib/api";
import type { ImportJob } from "@/lib/types";

const MAX_BYTES = 5 * 1024 * 1024;
const POLL_MS = 2000;
const CSV_HEADERS =
  "company_name, contact_name, phone, email, city, state, pin_code, business_type, notes, source_reference";

function isFinished(job: ImportJob | null): boolean {
  return job?.status === "succeeded" || job?.status === "failed";
}

export function LeadImport() {
  const api = useApi();
  const [file, setFile] = useState<File | null>(null);
  const [kind, setKind] = useState<"leads" | "customers">("leads");
  const [source, setSource] = useState("csv_import");
  const [job, setJob] = useState<ImportJob | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const jobId = job?.id ?? null;
  const finished = isFinished(job);

  // Poll the job every 2 s until it succeeds or fails.
  useEffect(() => {
    if (!jobId || finished) return;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const next = await api.get<ImportJob>(`/leads/imports/${jobId}`);
        if (!cancelled) setJob(next);
      } catch (err) {
        if (!cancelled) setError(describeError(err));
      }
    }, POLL_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [api, jobId, finished, job]);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (!file) {
      setError("Choose a CSV file.");
      return;
    }
    if (file.size > MAX_BYTES) {
      setError("The file is larger than 5 MB.");
      return;
    }
    const data = new FormData();
    data.append("file", file);
    data.append("kind", kind);
    data.append("source", source);
    setBusy(true);
    setJob(null);
    try {
      setJob(await api.request<ImportJob>("/leads/imports", { method: "POST", body: data }));
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section>
      <PageHeader title="Import CSV" />
      <form className="card" onSubmit={onSubmit}>
        <p className="muted">Accepted columns: {CSV_HEADERS}. Maximum file size 5 MB.</p>
        <ErrorBanner message={error} />
        <div className="form-grid">
          <Field label="CSV file">
            <input type="file" accept=".csv,text/csv" required onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </Field>
          <Field label="Import as">
            <select value={kind} onChange={(e) => setKind(e.target.value as "leads" | "customers")}>
              <option value="leads">Leads</option>
              <option value="customers">Customers</option>
            </select>
          </Field>
          <Field label="Source">
            <input required value={source} onChange={(e) => setSource(e.target.value)} />
          </Field>
        </div>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={busy || (job !== null && !finished)}>
            {busy ? "Uploading…" : "Upload"}
          </button>
        </div>
      </form>

      {job ? (
        <div className="card" aria-live="polite">
          <h2>
            Import {job.filename} <span className="badge">{job.status}</span>
          </h2>
          {!finished ? <p className="muted">Processing… this page checks again every 2 seconds.</p> : null}
          <div className="stat-grid">
            <div className="stat">
              <div className="stat-value">{job.total_rows}</div>
              <div className="stat-label">rows</div>
            </div>
            <div className="stat">
              <div className="stat-value">{job.created_count}</div>
              <div className="stat-label">created</div>
            </div>
            <div className="stat">
              <div className="stat-value">{job.duplicate_count}</div>
              <div className="stat-label">duplicates</div>
            </div>
            <div className="stat">
              <div className="stat-value">{job.error_count}</div>
              <div className="stat-label">errors</div>
            </div>
          </div>
          {job.finished_at ? <p className="muted">Finished {formatDate(job.finished_at)}</p> : null}
          {job.errors.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Row</th>
                    <th>Problem</th>
                  </tr>
                </thead>
                <tbody>
                  {job.errors.map((e, i) => (
                    <tr key={`${e.row}-${i}`}>
                      <td>{e.row}</td>
                      <td>{e.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
