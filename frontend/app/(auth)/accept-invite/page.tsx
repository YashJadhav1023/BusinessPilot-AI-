"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { useAuth } from "@/components/AuthProvider";
import { ErrorBanner, Field } from "@/components/ui";
import { describeError } from "@/lib/api";

function AcceptInviteForm() {
  const { acceptInvite } = useAuth();
  const router = useRouter();
  const token = useSearchParams().get("token") ?? "";
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await acceptInvite({ token, display_name: name, password });
      router.replace("/dashboard");
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-page">
      <div className="card auth-card">
        <h1>Join the team</h1>
        <p className="muted">
          You were invited to a BusinessPilot workspace. New here? Choose a password (12+ characters). Already have an
          account with this email? Enter its password.
        </p>
        <ErrorBanner message={token ? error : "This link has no invitation token."} />
        <form onSubmit={onSubmit}>
          <Field label="Your name">
            <input required value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Password">
            <input
              type="password"
              autoComplete="new-password"
              required
              minLength={12}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </Field>
          <button type="submit" className="btn btn-primary" disabled={busy || !token}>
            {busy ? "Joining…" : "Join"}
          </button>
        </form>
      </div>
    </main>
  );
}

export default function AcceptInvitePage() {
  return (
    <Suspense fallback={null}>
      <AcceptInviteForm />
    </Suspense>
  );
}
