"use client";

import { useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { ErrorBanner } from "@/components/ui";
import { describeError } from "@/lib/api";

interface Evidence {
  factor: string;
  points: number;
  detail: string;
  by: "rules" | "ai";
}

interface Qualification {
  score: number;
  evidence: Evidence[];
  unknowns: string[];
  recommendation?: string;
  summary: string | null;
  ai_used: boolean;
  ai_note: string | null;
}

interface Draft {
  message: string;
  channel: string;
  can_send: boolean;
  send_block_reason: string | null;
}

/** AI help for one lead. It scores and drafts; it never sends anything. */
export function AIPanel({ leadId, onScored }: { leadId: string; onScored?: () => void }) {
  const api = useApi();
  const [q, setQ] = useState<Qualification | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [channel, setChannel] = useState("whatsapp");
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

  return (
    <div className="card">
      <h2>AI assistant</h2>
      <p className="muted">Scores this lead and drafts messages. Nothing is sent without you.</p>
      <ErrorBanner message={error} />
      <div className="form-actions">
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy}
          onClick={() =>
            void run(async () => {
              setQ(await api.post<Qualification>(`/leads/${leadId}/qualify`, {}));
              onScored?.();
            })
          }
        >
          Score this lead
        </button>
        <select value={channel} onChange={(e) => setChannel(e.target.value)} aria-label="Channel">
          <option value="whatsapp">WhatsApp</option>
          <option value="email">Email</option>
          <option value="sms">SMS</option>
        </select>
        <button
          type="button"
          className="btn"
          disabled={busy}
          onClick={() =>
            void run(async () => setDraft(await api.post<Draft>("/ai/messages/draft", { lead_id: leadId, channel })))
          }
        >
          Draft a message
        </button>
      </div>

      {q && (
        <div>
          <p>
            <strong>Score: {q.score}/100</strong>
            {q.recommendation && <> – {q.recommendation}</>}
          </p>
          {q.summary && <p>{q.summary}</p>}
          {q.ai_note && <p className="muted">AI not used: {q.ai_note}</p>}
          <ul>
            {q.evidence.map((e, i) => (
              <li key={i}>
                {e.points > 0 ? "+" : ""}
                {e.points} {e.detail} {e.by === "ai" && <span className="muted">(AI, from the enquiry text)</span>}
              </li>
            ))}
          </ul>
          {q.unknowns.length > 0 && <p className="muted">Unknown: {q.unknowns.join("; ")}</p>}
        </div>
      )}

      {draft && (
        <div>
          <label>
            Draft (edit before use)
            <textarea rows={5} defaultValue={draft.message} />
          </label>
          <p className={draft.can_send ? "" : "muted"}>
            {draft.can_send
              ? "This customer agreed to messages on this channel."
              : draft.send_block_reason === "suppressed"
                ? "Do not send: this contact is on the suppression list."
                : "No consent recorded for this channel yet. Record consent before messaging."}
          </p>
        </div>
      )}
    </div>
  );
}
