"use client";

import { useState } from "react";
import { useApi, useAuth } from "@/components/AuthProvider";
import { ErrorBanner, Field, PageHeader, formatDate } from "@/components/ui";
import { describeError } from "@/lib/api";
import { useResource } from "@/lib/hooks";

const ROLES = ["admin", "manager", "sales", "marketing", "viewer"] as const;
type Role = (typeof ROLES)[number];

const ROLE_HELP: Record<string, string> = {
  owner: "Everything",
  admin: "Everything except changing the owner",
  manager: "Products, leads, imports, exports",
  sales: "Leads, customers, notes, consent",
  marketing: "Read only for now (social tools come later)",
  viewer: "Read only",
};

interface Member {
  user_id: string;
  email: string;
  display_name: string;
  role: string;
  joined_at: string;
}

interface Invitation {
  id: string;
  email: string;
  role: string;
  expires_at: string;
  accepted_at: string | null;
  revoked_at: string | null;
}

export function MembersPage() {
  const api = useApi();
  const { me } = useAuth();
  const canManage = me?.role === "owner" || me?.role === "admin";
  const members = useResource<{ items: Member[] }>("/members");
  const invites = useResource<{ items: Invitation[] }>(canManage ? "/members/invitations" : null);
  const [form, setForm] = useState<{ email: string; role: Role }>({ email: "", role: "sales" });
  const [link, setLink] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function act(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      members.reload();
      invites.reload();
    } catch (err) {
      setError(describeError(err));
    }
  }

  const invite = (e: React.FormEvent) => {
    e.preventDefault();
    void act(async () => {
      const r = await api.post<{ invite_url: string }>("/members/invitations", form);
      setLink(r.invite_url);
      setForm({ email: "", role: "sales" });
    });
  };

  return (
    <section>
      <PageHeader title="Team" />
      <ErrorBanner message={error ?? members.error} />

      {canManage && (
        <form className="card" onSubmit={invite}>
          <h2>Invite a team member</h2>
          <div className="form-grid">
            <Field label="Email *">
              <input required type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
            </Field>
            <Field label="Role">
              <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
                {ROLES.map((r) => (
                  <option key={r} value={r}>
                    {r} – {ROLE_HELP[r]}
                  </option>
                ))}
              </select>
            </Field>
          </div>
          <div className="form-actions">
            <button type="submit" className="btn btn-primary">
              Create invitation
            </button>
          </div>
          {link && (
            <div className="card">
              <p>
                Send this link to the person (WhatsApp or email). It works once and is shown only now. Email sending is
                added in Milestone 4.
              </p>
              <input readOnly value={link} onFocus={(e) => e.target.select()} />
            </div>
          )}
        </form>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Name</th>
              <th>Email</th>
              <th>Role</th>
              <th>Joined</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {(members.data?.items ?? []).map((m) => (
              <tr key={m.user_id}>
                <td>{m.display_name}</td>
                <td>{m.email}</td>
                <td>
                  {canManage && m.role !== "owner" ? (
                    <select
                      value={m.role}
                      onChange={(e) => void act(() => api.patch(`/members/${m.user_id}`, { role: e.target.value }))}
                    >
                      {ROLES.map((r) => (
                        <option key={r} value={r}>
                          {r}
                        </option>
                      ))}
                    </select>
                  ) : (
                    m.role
                  )}
                </td>
                <td>{formatDate(m.joined_at)}</td>
                <td>
                  {canManage && m.role !== "owner" && (
                    <button
                      type="button"
                      className="btn btn-small btn-danger"
                      onClick={() => {
                        if (window.confirm(`Remove ${m.display_name} from this workspace?`))
                          void act(() => api.del(`/members/${m.user_id}`));
                      }}
                    >
                      Remove
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {canManage && (invites.data?.items ?? []).some((i) => !i.accepted_at && !i.revoked_at) && (
        <>
          <h2>Open invitations</h2>
          <div className="table-wrap">
            <table>
              <tbody>
                {(invites.data?.items ?? [])
                  .filter((i) => !i.accepted_at && !i.revoked_at)
                  .map((i) => (
                    <tr key={i.id}>
                      <td>{i.email}</td>
                      <td>{i.role}</td>
                      <td>expires {formatDate(i.expires_at)}</td>
                      <td>
                        <button
                          type="button"
                          className="btn btn-small btn-danger"
                          onClick={() => void act(() => api.del(`/members/invitations/${i.id}`))}
                        >
                          Cancel
                        </button>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
