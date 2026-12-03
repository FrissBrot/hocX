"use client";

import { useCallback, useRef, useState } from "react";

import { browserApiFetch } from "@/lib/api/client";

import type { DashboardData, DashboardFocusId, DashboardLayoutItem, DashboardLayoutResponse } from "./dashboard-types";

/** Daten der Übersicht (GET /api/dashboard) und das persönliche Layout (PUT /api/users/me/dashboard).
 * Nach dem Speichern lädt die Übersicht neu: neue Widgets brauchen ihre Zusammenfassung, und der
 * Server entfernt, was nicht (mehr) erlaubt ist. */
export function useDashboard(initial: DashboardData | null) {
  const [data, setData] = useState<DashboardData | null>(initial);
  const [loading, setLoading] = useState(initial === null);
  const [failed, setFailed] = useState(false);
  const request = useRef(0);

  const reload = useCallback(async () => {
    const id = ++request.current;
    setLoading(true);
    try {
      const next = await browserApiFetch<DashboardData>("/api/dashboard");
      if (id === request.current) {
        setData(next);
        setFailed(false);
      }
    } catch {
      if (id === request.current) setFailed(true);
    } finally {
      if (id === request.current) setLoading(false);
    }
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
