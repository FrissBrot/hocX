"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { browserApiFetch } from "@/lib/api/client";
import type { StatisticsOverview } from "@/types/api";

import { statisticsPath } from "./statistics-model";

/**
 * Jahr und Vorjahresvergleich der Statistikseite (Desktop und Mobile). Die erste Auswahl kommt
 * vom Server (initialData), jede Änderung lädt nach; ein veraltetes Ergebnis überschreibt nie
 * ein neueres.
 */
export function useStatisticsOverview(initialData: StatisticsOverview | null, initialYear: number, initialCompare = true) {
  const [year, setYear] = useState(initialYear);
  const [compare, setCompare] = useState(initialCompare);
  const [data, setData] = useState<StatisticsOverview | null>(initialData);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const first = useRef(true);

  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    let cancelled = false;
    setLoading(true);
    browserApiFetch<StatisticsOverview>(statisticsPath(year, compare))
      .then((overview) => {
        if (cancelled) return;
        setData(overview);
        setFailed(false);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [year, compare]);

  const years = data?.available_years?.length ? data.available_years : [initialYear];
  // Vergleich nur, wenn es im Vorjahr Daten gibt.
  const canCompare = years.includes(year - 1);

  return { year, setYear, compare: compare && canCompare, setCompare, canCompare, years, data, loading, failed };
}

/** Kennzahlen des laufenden Jahres für die Übersicht (Widget «Anwesenheit», Statistik-Karte Mobile).
 * failed: Laden gescheitert (Zeitlimit, keine Berechtigung, Server) - die Aufrufer zeigen dann einen
 * Fehler mit «Erneut laden» bzw. blenden die Karte aus, statt endlos «Wird geladen …» (1.12.2). */
export function useYearOverview(year: number) {
  const [data, setData] = useState<StatisticsOverview | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let cancelled = false;
    setFailed(false);
    browserApiFetch<StatisticsOverview>(statisticsPath(year, false, true))
      .then((overview) => {
        if (!cancelled) setData(overview);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [year, attempt]);
  const retry = useCallback(() => setAttempt((value) => value + 1), []);
  return { data, failed, retry };
}
