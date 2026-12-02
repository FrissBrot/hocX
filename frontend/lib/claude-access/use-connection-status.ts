"use client";

// Schritt «In Claude verbinden» (Design 2026-12-02): die Seite merkt selbst, wenn die Zustimmung
// in Claude durch ist. Fragt den schlanken Zustand der eigenen Verbindung ab, solange sie
// vorbereitet ist und das Zeitfenster läuft; im Hintergrund-Tab pausiert es.

import { useEffect, useState } from "react";

import { fetchClaudeConnectionStatus } from "@/lib/claude-access/api";
import type { ClaudeConnectionState } from "@/lib/claude-access/types";

export const STATUS_POLL_MS = 4000;

export function useConnectionStatus(connectionId: string | null, enabled: boolean, initial: ClaudeConnectionState | null) {
  const [state, setState] = useState<ClaudeConnectionState | null>(initial);

  useEffect(() => {
    setState(initial);
    // nur beim Wechsel der Verbindung bzw. nach «Neu vorbereiten» (neues initial)
  }, [initial]);

  const waiting = enabled && connectionId !== null && (state === null || state.status === "pending")
    && !(state?.pending_until && new Date(state.pending_until).getTime() <= Date.now());

  useEffect(() => {
    if (!waiting || !connectionId) return;
    let cancelled = false;
    let timer = 0;
    const tick = () => {
      if (cancelled) return;
      if (typeof document !== "undefined" && document.visibilityState === "hidden") {
        timer = window.setTimeout(tick, STATUS_POLL_MS);
        return;
      }
      fetchClaudeConnectionStatus(connectionId)
        .then((next) => {
          if (!cancelled && next) setState(next);
        })
        .catch(() => {
          // Netz/Rate-Limit: beim nächsten Takt erneut (die Anzeige bleibt «Warte auf Claude»)
        })
        .finally(() => {
          if (!cancelled) timer = window.setTimeout(tick, STATUS_POLL_MS);
        });
    };
    timer = window.setTimeout(tick, STATUS_POLL_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [waiting, connectionId]);

  return state;
}

/** Restzeit bis `until` als «m:ss» (null, wenn vorbei oder unbekannt). */
export function remainingLabel(until: string | null | undefined, now: number): string | null {
  if (!until) return null;
  const ms = new Date(until).getTime() - now;
  if (!Number.isFinite(ms) || ms <= 0) return null;
  const seconds = Math.floor(ms / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}
