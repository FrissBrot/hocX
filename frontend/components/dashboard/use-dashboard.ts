"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { browserApiFetch } from "@/lib/api/client";

import type { DashboardData, DashboardFocusId, DashboardLayoutItem, DashboardLayoutResponse } from "./dashboard-types";

/** Wartezeit vor der automatischen Wiederholung, wenn das erste Laden im Browser scheitert. */
export const DASHBOARD_RETRY_DELAY_MS = 2000;

/** Daten der Übersicht (GET /api/dashboard) und das persönliche Layout (PUT /api/users/me/dashboard).
 * Nach dem Speichern lädt die Übersicht neu: neue Widgets brauchen ihre Zusammenfassung, und der
 * Server entfernt, was nicht (mehr) erlaubt ist.
 *
 * Fehlt die serverseitig geladene Übersicht (Fehler, Zeitlimit oder Überlast beim Seitenaufbau),
 * lädt der Browser sie beim Öffnen selbst nach - einmal automatisch wiederholt, danach «Erneut
 * laden». Vorher blieb die Seite dann für immer auf «Wird geladen …» (1.12.2). */
export function useDashboard(initial: DashboardData | null) {
  const [data, setData] = useState<DashboardData | null>(initial);
  const [loading, setLoading] = useState(initial === null);
  const [failed, setFailed] = useState(false);
  const request = useRef(0);

  /** retries: automatische Wiederholungen mit wachsender Wartezeit (nur beim ersten Laden). */
  const load = useCallback(async (retries: number) => {
    const id = ++request.current;
    setLoading(true);
    setFailed(false);
    for (let attempt = 0; ; attempt++) {
      try {
        const next = await browserApiFetch<DashboardData>("/api/dashboard");
        if (id === request.current) {
          setData(next);
          setLoading(false);
        }
        return;
      } catch {
        if (id !== request.current) return;
        if (attempt >= retries) {
          setFailed(true);
          setLoading(false);
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, DASHBOARD_RETRY_DELAY_MS * 2 ** attempt));
        if (id !== request.current) return;
      }
    }
  }, []);

  const reload = useCallback(() => load(0), [load]);

  useEffect(() => {
    if (initial !== null) return;
    void load(1);
    // Verlassen der Seite: späte Antworten verwerfen
    return () => {
      request.current++;
    };
    // Nur beim Öffnen: danach lädt die Übersicht über reload() nach
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const saveLayout = useCallback(
    /** layout: neues Layout des Schwerpunkts, null = unverändert (nur Schwerpunkt), "reset" = Standard. */
    async (focus: DashboardFocusId, layout: DashboardLayoutItem[] | null | "reset") => {
      if (!data) return;
      await browserApiFetch<DashboardLayoutResponse>("/api/users/me/dashboard", {
        method: "PUT",
        body: JSON.stringify({
          focus,
          widgets: layout === "reset" ? null : layout,
          reset: layout === "reset",
          version: data.layout_version,
        }),
      });
      await reload();
    },
    [data, reload],
  );

  return { data, loading, failed, reload, saveLayout };
}
