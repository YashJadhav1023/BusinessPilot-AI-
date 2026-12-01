"use client";

import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { API_BASE_URL, ApiError, parseError } from "@/lib/api";
import type { Me, TokenBody } from "@/lib/types";

// The access token is held in memory only (a ref inside this provider).
// It is never written to localStorage, sessionStorage or a JS-set cookie.
// The refresh token is an HttpOnly cookie that only the browser and API see.

type Status = "loading" | "authenticated" | "unauthenticated";

export interface RequestOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
}

export interface Api {
  request<T>(path: string, opts?: RequestOptions): Promise<T>;
  get<T>(path: string): Promise<T>;
  post<T>(path: string, body?: unknown): Promise<T>;
  put<T>(path: string, body?: unknown): Promise<T>;
  patch<T>(path: string, body?: unknown): Promise<T>;
  del(path: string): Promise<void>;
  /** Fetch an authenticated file and trigger a browser download. */
  download(path: string, filename: string): Promise<void>;
}

interface AuthContextValue {
  status: Status;
  me: Me | null;
  api: Api;
  login(email: string, password: string, tenantId?: string): Promise<void>;
  register(body: RegisterBody): Promise<void>;
  acceptInvite(body: { token: string; display_name: string; password: string }): Promise<void>;
  logout(): Promise<void>;
  switchTenant(tenantId: string): Promise<void>;
  reloadMe(): Promise<void>;
}

export interface RegisterBody {
  email: string;
  password: string;
  display_name: string;
  business_name: string;
  industry?: string;
}

const AuthContext = createContext<AuthContextValue | null>(null);

async function postJson(path: string, body: unknown, headers: Record<string, string> = {}): Promise<Response> {
  return fetch(`${API_BASE_URL}${path}`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json", ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const tokenRef = useRef<string | null>(null);
  const refreshInFlight = useRef<Promise<boolean> | null>(null);
  const [status, setStatus] = useState<Status>("loading");
  const [me, setMe] = useState<Me | null>(null);

  const clearSession = useCallback(() => {
    tokenRef.current = null;
    setMe(null);
    setStatus("unauthenticated");
  }, []);

  /** Rotate the refresh cookie and get a new access token. Single-flight. */
  const refresh = useCallback((): Promise<boolean> => {
    if (!refreshInFlight.current) {
      refreshInFlight.current = (async () => {
        try {
          const res = await postJson("/auth/refresh", undefined, { "X-BP-CSRF": "1" });
          if (!res.ok) return false;
          const body = (await res.json()) as TokenBody;
          tokenRef.current = body.access_token;
          return true;
        } catch {
          return false;
        } finally {
          refreshInFlight.current = null;
        }
      })();
    }
    return refreshInFlight.current;
  }, []);

  const rawFetch = useCallback(async (path: string, opts: RequestOptions = {}): Promise<Response> => {
    const send = () => {
      const headers: Record<string, string> = { ...opts.headers };
      if (tokenRef.current) headers.Authorization = `Bearer ${tokenRef.current}`;
      let body: BodyInit | undefined;
      if (opts.body instanceof FormData) {
        body = opts.body;
      } else if (opts.body !== undefined) {
        headers["Content-Type"] = "application/json";
        body = JSON.stringify(opts.body);
      }
      return fetch(`${API_BASE_URL}${path}`, {
        method: opts.method ?? "GET",
        credentials: "include",
        headers,
        body,
      });
    };
    let res = await send();
    if (res.status === 401) {
      if (await refresh()) {
        res = await send();
      }
      if (res.status === 401) {
        clearSession();
        router.replace("/login");
        throw new ApiError(401, "Your session has expired. Please sign in again.");
      }
    }
    return res;
  }, [refresh, clearSession, router]);

  const api = useMemo<Api>(() => {
    const request = async <T,>(path: string, opts: RequestOptions = {}): Promise<T> => {
      const res = await rawFetch(path, opts);
      if (!res.ok) throw await parseError(res);
      if (res.status === 204) return undefined as T;
      return (await res.json()) as T;
    };
    return {
      request,
      get: <T,>(path: string) => request<T>(path),
      post: <T,>(path: string, body?: unknown) => request<T>(path, { method: "POST", body }),
      put: <T,>(path: string, body?: unknown) => request<T>(path, { method: "PUT", body }),
      patch: <T,>(path: string, body?: unknown) => request<T>(path, { method: "PATCH", body }),
      del: (path: string) => request<void>(path, { method: "DELETE" }),
      download: async (path: string, filename: string) => {
        const res = await rawFetch(path);
        if (!res.ok) throw await parseError(res);
        const url = URL.createObjectURL(await res.blob());
        const a = document.createElement("a");
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
      },
    };
  }, [rawFetch]);

  const loadMe = useCallback(async () => {
    const data = await api.get<Me>("/me");
    setMe(data);
    setStatus("authenticated");
  }, [api]);

  const acceptToken = useCallback(
    async (res: Response) => {
      if (!res.ok) throw await parseError(res);
      const body = (await res.json()) as TokenBody;
      tokenRef.current = body.access_token;
      await loadMe();
    },
    [loadMe],
  );

  // On app load, try to restore the session from the refresh cookie.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const ok = await refresh();
      if (cancelled) return;
      if (!ok) {
        clearSession();
        return;
      }
      try {
        await loadMe();
      } catch {
        if (!cancelled) clearSession();
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [refresh, loadMe, clearSession]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      me,
      api,
      login: async (email, password, tenantId) => {
        await acceptToken(await postJson("/auth/login", { email, password, ...(tenantId ? { tenant_id: tenantId } : {}) }));
      },
      register: async (body) => {
        await acceptToken(await postJson("/auth/register", body));
      },
      acceptInvite: async (body) => {
        await acceptToken(await postJson("/auth/accept-invite", body));
      },
      logout: async () => {
        try {
          await api.request<void>("/auth/logout", { method: "POST" });
        } catch {
          // Clear local state even if the server call fails.
        }
        clearSession();
        router.replace("/login");
      },
      switchTenant: async (tenantId) => {
        const body = await api.post<TokenBody>("/auth/switch-tenant", { tenant_id: tenantId });
        tokenRef.current = body.access_token;
        await loadMe();
      },
      reloadMe: loadMe,
    }),
    [status, me, api, acceptToken, clearSession, router, loadMe],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}

export function useApi(): Api {
  return useAuth().api;
}
