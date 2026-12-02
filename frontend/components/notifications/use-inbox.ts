"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { notifyInboxChanged, onInboxChanged, syncInboxUnread } from "@/lib/inbox/inbox-store";
import type { InboxItem, InboxList } from "@/types/api";

export type InboxQuery = { unread: boolean; categories: string[] | null; limit: number };

function queryString(query: InboxQuery, before?: string): string {
  const params = new URLSearchParams();
  if (query.unread) params.set("unread", "true");
  for (const category of query.categories ?? []) params.append("category", category);
  params.set("limit", String(query.limit));
  if (before) params.set("before", before);
  return params.toString();
}

/** Liste der eigenen Benachrichtigungen (Glocke und Seite) samt Aktionen gelesen/ungelesen. */
export function useInboxList(query: InboxQuery, enabled = true) {
  const t = useTranslations("inbox");
  const showToast = useToast();
  const [data, setData] = useState<InboxList | null>(null);
  const [error, setError] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const key = queryString(query);
  const keyRef = useRef(key);
  keyRef.current = key;

  const load = useCallback(async () => {
    const requested = key;
    try {
      const loaded = await browserApiFetch<InboxList>(`/api/inbox?${requested}`);
      if (keyRef.current === requested) {
        setData(loaded);
        setError(false);
      }
      syncInboxUnread(loaded.unread);
    } catch {
      if (keyRef.current === requested) setError(true);
    }
  }, [key]);

  useEffect(() => {
    if (!enabled) return;
    void load();
    return onInboxChanged(() => void load());
  }, [enabled, load]);

  const loadMore = useCallback(async () => {
    const last = data?.items[data.items.length - 1];
    if (!last || !data?.has_more) return;
    setLoadingMore(true);
    try {
      const more = await browserApiFetch<InboxList>(`/api/inbox?${queryString(query, last.id)}`);
      setData((current) => current ? { ...more, items: [...current.items, ...more.items] } : more);
    } catch (err) {
      showToast(err instanceof Error ? err.message : t("loadFailed"), "error");
    } finally {
      setLoadingMore(false);
    }
  }, [data, query, showToast, t]);

  const setRead = useCallback(async (item: InboxItem, read: boolean, quiet = false) => {
    setBusyId(item.id);
    try {
      const updated = await browserApiFetch<InboxItem>(`/api/inbox/items/${item.id}/read`, { method: "POST", body: JSON.stringify({ read }) });
      setData((current) => current ? { ...current, items: current.items.map((row) => (row.id === updated.id ? updated : row)) } : current);
      if (!quiet) showToast(updated.read ? t("markedRead") : t("markedUnread"), "success");
      notifyInboxChanged();
    } catch (err) {
      if (!quiet) showToast(err instanceof Error ? err.message : t("saveFailed"), "error");
    } finally {
      setBusyId(null);
    }
  }, [showToast, t]);

  const readAll = useCallback(async (categories: string[] | null) => {
    try {
      const summary = await browserApiFetch<{ unread: number }>("/api/inbox/read-all", {
        method: "POST",
        body: JSON.stringify({ categories }),
      });
      showToast(t("allMarkedRead"), "success");
      notifyInboxChanged(summary?.unread);
    } catch (err) {
      showToast(err instanceof Error ? err.message : t("saveFailed"), "error");
    }
  }, [showToast, t]);

  return { data, error, busyId, loadingMore, load, loadMore, setRead, readAll };
}
