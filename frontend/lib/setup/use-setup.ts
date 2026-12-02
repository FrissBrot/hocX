"use client";

import { useCallback, useEffect, useState } from "react";

import { browserApiFetch } from "@/lib/api/client";
import type { SetupState, SetupSummary } from "@/types/api";

/** GET /api/setup (Karte, Übersicht). Mit `initial` (Server-Vorladung) kein erster Abruf;
 * `reload` nach jeder Änderung. */
export function useSetupState(initial: SetupState | null = null) {
  const [state, setState] = useState<SetupState | null>(initial);
  const enabled = initial === null;
  const [failed, setFailed] = useState(false);
  const reload = useCallback(async () => {
    try {
      setState(await browserApiFetch<SetupState>("/api/setup"));
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);
  useEffect(() => {
    if (enabled) void reload();
  }, [enabled, reload]);
  return { state, setState, failed, reload };
}

/** Zahl offener Schritte für das Badge in den Einstellungen (GET /api/setup/summary). Ausgeblendet
 * (Modus «off») oder nicht ladbar: null. */
export function useSetupOpenCount(enabled: boolean): number | null {
  const [count, setCount] = useState<number | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    browserApiFetch<SetupSummary>("/api/setup/summary")
      .then((summary) => {
        if (!cancelled) setCount(summary && summary.mode !== "off" ? summary.progress.open : null);
      })
      .catch(() => {
        if (!cancelled) setCount(null);
      });
    return () => {
      cancelled = true;
    };
  }, [enabled]);
  return count;
}
