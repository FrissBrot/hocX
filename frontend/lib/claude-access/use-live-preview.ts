"use client";

// «Was Claude sehen würde» im Assistenten (Design 2026-12-02): dieselbe Policy wie beim Abruf im
// Zählmodus (POST /me/preview mit counts_only), verzögert nach jeder Änderung. Gezählt wird nur,
// was die Person selbst lesen darf (Backend schneidet mit ihren Rechten und der Obergrenze).

import { useEffect, useRef, useState } from "react";

import { previewClaudeConfig } from "@/lib/claude-access/api";
import { configAreas } from "@/lib/claude-access/config";
import type { ClaudeArea, ClaudeConnectionConfig, ClaudePreview } from "@/lib/claude-access/types";

const DEBOUNCE_MS = 450;

/**
 * Konfiguration, die das Backend zählen kann: Bereiche mit Eingabefehlern (Zeitraum verkehrt,
 * Abgaben ohne Auswahl) fallen weg; ihre Zahl steht als 0 bzw. «noch offen» da.
 */
export function previewableConfig(config: ClaudeConnectionConfig): ClaudeConnectionConfig {
  const next: ClaudeConnectionConfig = { ...config };
  const badRange = (filter: { date_from: string | null; date_to: string | null } | null | undefined) =>
    Boolean(filter?.date_from && filter.date_to && filter.date_from > filter.date_to);
  if (badRange(next.protocols)) delete next.protocols;
  if (badRange(next.photos)) delete next.photos;
  if (badRange(next.events)) delete next.events;
  if (badRange(next.files)) delete next.files;
  if (next.submissions && next.submissions.assignment_ids.length === 0) delete next.submissions;
  return next;
}

export type LivePreview = {
  /** Zahl je Bereich; null = (noch) unbekannt */
  counts: Partial<Record<ClaudeArea, number | null>>;
  loading: boolean;
  failed: boolean;
};

export function useLivePreview(config: ClaudeConnectionConfig, enabled: boolean): LivePreview {
  const [state, setState] = useState<{ key: string; preview: ClaudePreview | null }>({ key: "", preview: null });
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const cache = useRef(new Map<string, ClaudePreview>());
  const countable = previewableConfig(config);
  const key = JSON.stringify(countable);
  const areas = configAreas(countable);

  useEffect(() => {
    if (!enabled || areas.length === 0) {
      setLoading(false);
      return;
    }
    const cached = cache.current.get(key);
    if (cached) {
      setState({ key, preview: cached });
      setLoading(false);
      setFailed(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    const timer = window.setTimeout(() => {
      previewClaudeConfig(JSON.parse(key) as ClaudeConnectionConfig, { countsOnly: true })
        .then((preview) => {
          if (cancelled) return;
          cache.current.set(key, preview);
          setState({ key, preview });
          setFailed(false);
        })
        .catch(() => {
          if (!cancelled) setFailed(true);
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    }, DEBOUNCE_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
    // areas.length folgt aus key
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, enabled]);

  const counts: LivePreview["counts"] = {};
  for (const area of configAreas(config)) {
    if (!countable[area]) {
      // Abgaben ohne Auswahl zeigen nichts; ein verkehrter Zeitraum ist noch unbekannt
      counts[area] = area === "submissions" ? 0 : null;
      continue;
    }
    const value = state.preview?.counts[area];
    counts[area] = typeof value === "number" ? value : null;
  }
  return { counts, loading, failed };
}
