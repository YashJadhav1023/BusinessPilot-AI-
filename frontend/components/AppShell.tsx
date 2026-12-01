"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useAuth } from "@/components/AuthProvider";
import { describeError } from "@/lib/api";

const NAV: { href: string; label: string }[] = [
  { href: "/dashboard", label: "Dashboard" },
  { href: "/leads", label: "Leads" },
  { href: "/leads/import", label: "Import CSV" },
  { href: "/leads/sources", label: "Lead sources" },
  { href: "/leads/forms", label: "Website form" },
  { href: "/customers", label: "Customers" },
  { href: "/products", label: "Products" },
  { href: "/profile", label: "Business profile" },
  { href: "/settings/suppressions", label: "Suppressions" },
  { href: "/settings/team", label: "Team" },
  { href: "/social", label: "Social" },
  { href: "/calendar", label: "Calendar" },
  { href: "/developer", label: "Developer" },
];

function isActive(pathname: string, href: string): boolean {
  if (href === "/leads")
    return (
      pathname === "/leads" ||
      (pathname.startsWith("/leads/") &&
        !pathname.startsWith("/leads/import") &&
        !pathname.startsWith("/leads/sources") &&
        !pathname.startsWith("/leads/forms"))
    );
  return pathname === href || pathname.startsWith(`${href}/`);
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const { status, me, logout, switchTenant } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const [navOpen, setNavOpen] = useState(false);
  const [switchError, setSwitchError] = useState<string | null>(null);
  const [switching, setSwitching] = useState(false);

  useEffect(() => {
    if (status === "unauthenticated") router.replace("/login");
  }, [status, router]);

  if (status !== "authenticated" || !me) {
    return <div className="center-screen">Loading…</div>;
  }

  async function onSwitch(tenantId: string) {
    setSwitchError(null);
    setSwitching(true);
    try {
      await switchTenant(tenantId);
      router.push("/dashboard");
      router.refresh();
    } catch (err) {
      setSwitchError(describeError(err));
    } finally {
      setSwitching(false);
    }
  }

  return (
    <div className="shell">
      <header className="topbar">
        <button
          type="button"
          className="btn btn-ghost nav-toggle"
          aria-expanded={navOpen}
          aria-controls="sidenav"
          onClick={() => setNavOpen((o) => !o)}
        >
          Menu
        </button>
        <Link href="/dashboard" className="brand">
          BusinessPilot AI
        </Link>
        <div className="topbar-right">
          <label className="workspace">
            <span className="sr-only">Workspace</span>
            <select
              value={me.active_tenant_id}
              disabled={switching || me.memberships.length < 2}
              onChange={(e) => void onSwitch(e.target.value)}
            >
              {me.memberships.map((m) => (
                <option key={m.tenant_id} value={m.tenant_id}>
                  {m.tenant_name} ({m.role})
                </option>
              ))}
            </select>
          </label>
          <span className="user-name" title={me.email}>
            {me.display_name}
          </span>
          <button type="button" className="btn" onClick={() => void logout()}>
            Log out
          </button>
        </div>
      </header>
      {switchError ? (
        <p className="alert alert-error shell-alert" role="alert">
          {switchError}
        </p>
      ) : null}
      <div className="shell-body">
        <nav id="sidenav" className={`sidenav${navOpen ? " open" : ""}`} aria-label="Main">
          <ul>
            {NAV.map((item) => (
              <li key={item.href}>
                <Link
                  href={item.href}
                  className={isActive(pathname, item.href) ? "active" : undefined}
                  aria-current={isActive(pathname, item.href) ? "page" : undefined}
                  onClick={() => setNavOpen(false)}
                >
                  {item.label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
        <main className="content" key={me.active_tenant_id}>
          {children}
        </main>
      </div>
    </div>
  );
}
