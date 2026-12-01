"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useAuth } from "@/components/AuthProvider";
import { ErrorBanner, Field } from "@/components/ui";
import { describeError } from "@/lib/api";

export default function RegisterPage() {
  const { status, register } = useAuth();
  const router = useRouter();
  const [form, setForm] = useState({ email: "", password: "", display_name: "", business_name: "", industry: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (status === "authenticated") router.replace("/dashboard");
  }, [status, router]);

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (form.password.length < 12 || form.password.length > 128) {
      setError("Password must be 12 to 128 characters.");
      return;
    }
    setBusy(true);
    try {
      const { industry, ...rest } = form;
      await register(industry.trim() ? { ...rest, industry: industry.trim() } : rest);
      router.replace("/profile");
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-page">
      <div className="card auth-card">
        <h1>Create your account</h1>
        <p className="muted">This also creates your first business workspace.</p>
        <ErrorBanner message={error} />
        <form onSubmit={onSubmit}>
          <Field label="Your name">
            <input required autoComplete="name" value={form.display_name} onChange={set("display_name")} />
          </Field>
          <Field label="Email">
            <input type="email" required autoComplete="email" value={form.email} onChange={set("email")} />
          </Field>
          <Field label="Password" hint="12 to 128 characters">
            <input
              type="password"
              required
              minLength={12}
              maxLength={128}
              autoComplete="new-password"
              value={form.password}
              onChange={set("password")}
            />
          </Field>
          <Field label="Business name">
            <input required autoComplete="organization" value={form.business_name} onChange={set("business_name")} />
          </Field>
          <Field label="Industry (optional)">
            <input value={form.industry} onChange={set("industry")} />
          </Field>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy ? "Creating…" : "Create account"}
          </button>
        </form>
        <p>
          Already have an account? <Link href="/login">Sign in</Link>
        </p>
      </div>
    </main>
  );
}
