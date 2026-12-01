"use client";

import Link from "next/link";
import { ErrorBanner, PageHeader } from "@/components/ui";
import { useResource } from "@/lib/hooks";
import { LEAD_STATUSES, type Pipeline } from "@/lib/types";

export function PipelineSummary() {
  const { data, error, loading, reload } = useResource<Pipeline>("/leads/pipeline");
  const total = LEAD_STATUSES.reduce((sum, s) => sum + (data?.counts[s] ?? 0), 0);

  return (
    <section>
      <PageHeader title="Dashboard">
        <button type="button" className="btn" onClick={reload} disabled={loading}>
          Refresh
        </button>
        <Link href="/leads" className="btn btn-primary">
          Add lead
        </Link>
      </PageHeader>
      <ErrorBanner message={error} />
      <div className="card">
        <h2>Lead pipeline</h2>
        {loading && !data ? (
          <p className="muted">Loading…</p>
        ) : (
          <>
            <p className="muted">{total} leads in total</p>
            <div className="stat-grid">
              {LEAD_STATUSES.map((s) => (
                <Link key={s} href={`/leads?status=${s}`} className="stat">
                  <div className="stat-value">{data?.counts[s] ?? 0}</div>
                  <div className="stat-label">{s}</div>
                </Link>
              ))}
            </div>
          </>
        )}
      </div>
    </section>
  );
}
