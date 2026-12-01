"use client";

import { useCallback, useEffect, useState } from "react";
import { useApi } from "@/components/AuthProvider";
import { describeError } from "@/lib/api";
import type { Page } from "@/lib/types";

interface ResourceState<T> {
  key: string | null;
  data: T | null;
  error: string | null;
}

/** GET a resource; re-fetches when `path` changes or `reload()` is called. Pass null to skip. */
export function useResource<T>(path: string | null) {
  const api = useApi();
  const [version, setVersion] = useState(0);
  const [state, setState] = useState<ResourceState<T>>({ key: null, data: null, error: null });
  const key = path === null ? null : `${path}#${version}`;

  useEffect(() => {
    if (path === null) return;
    let cancelled = false;
    const k = `${path}#${version}`;
    api.get<T>(path).then(
      (data) => !cancelled && setState({ key: k, data, error: null }),
      (err: unknown) => !cancelled && setState((s) => ({ key: k, data: s.data, error: describeError(err) })),
    );
    return () => {
      cancelled = true;
    };
  }, [api, path, version]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);
  return {
    data: state.data,
    error: state.error,
    loading: key !== null && state.key !== key,
    reload,
    setData: (data: T) => setState((s) => ({ ...s, data })),
  };
}

interface ListState<T> {
  key: string | null;
  items: T[];
  next: string | null;
  error: string | null;
  loadingMore: boolean;
}

function withCursor(path: string, cursor: string): string {
  return `${path}${path.includes("?") ? "&" : "?"}cursor=${encodeURIComponent(cursor)}`;
}

/** Cursor-paginated list ({items, next_cursor}). `path` should already carry filters and limit. */
export function useCursorList<T>(path: string) {
  const api = useApi();
  const [version, setVersion] = useState(0);
  const [state, setState] = useState<ListState<T>>({ key: null, items: [], next: null, error: null, loadingMore: false });
  const key = `${path}#${version}`;

  useEffect(() => {
    let cancelled = false;
    const k = `${path}#${version}`;
    api.get<Page<T>>(path).then(
      (page) => !cancelled && setState({ key: k, items: page.items, next: page.next_cursor, error: null, loadingMore: false }),
      (err: unknown) =>
        !cancelled && setState({ key: k, items: [], next: null, error: describeError(err), loadingMore: false }),
    );
    return () => {
      cancelled = true;
    };
  }, [api, path, version]);

  const loadMore = useCallback(async () => {
    if (!state.next || state.key !== key) return;
    const cursor = state.next;
    setState((s) => ({ ...s, loadingMore: true }));
    try {
      const page = await api.get<Page<T>>(withCursor(path, cursor));
      setState((s) =>
        s.key === key ? { ...s, items: [...s.items, ...page.items], next: page.next_cursor, loadingMore: false } : s,
      );
    } catch (err) {
      setState((s) => ({ ...s, error: describeError(err), loadingMore: false }));
    }
  }, [api, path, key, state.next, state.key]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);

  const replaceItem = useCallback((id: string, item: T) => {
    setState((s) => ({ ...s, items: s.items.map((it) => ((it as { id: string }).id === id ? item : it)) }));
  }, []);

  return {
    items: state.items,
    error: state.error,
    loading: state.key !== key,
    loadingMore: state.loadingMore,
    hasMore: state.next !== null && state.key === key,
    loadMore,
    reload,
    replaceItem,
  };
}
