"use client";

// Finanz-Diagramm im Protokoll-Block «Diagramm» (FD, 1.18). Lädt die Daten aus der einen Datenquelle
// (GET /statistics/finance-charts, Standard-Buch) und zeichnet genau EIN Diagramm. Recharts erst bei
// Bedarf (next/dynamic -> Bundle-Budget). Ohne Finanzrecht/-Feature (403) bleibt der Block leer, wie
// das bestehende «Finanzen pro Monat»-Diagramm. Im abgeschlossenen Protokoll/PDF sind die Werte
// eingefroren (der Export rendert serverseitig über denselben Rechenkern zum Abschlusszeitpunkt).
import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { useLocale, useTranslations } from "next-intl";

import { browserApiFetch } from "@/lib/api/client";
import type { FinanceCharts } from "@/types/api";
import type { FinanceChartLabels, FinanceChartType } from "@/components/statistics/finance-charts-preview";

const FinanceChart = dynamic(
  () => import("@/components/statistics/finance-charts-preview").then((m) => m.FinanceChart),
  { ssr: false },
);

export function FinanceChartBlock({ chartType }: { chartType: FinanceChartType }) {
  const tc = useTranslations("protocols.chart");
  const locale = useLocale();
  const [data, setData] = useState<FinanceCharts | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "hidden">("loading");
  // Beschriftungen aus dem Protokoll-Bereich (kein statistics-Namespace auf der Protokollroute).
  const labels: FinanceChartLabels = {
    current: tc("financeLabels.current"),
    prior: tc("financeLabels.prior"),
    income: tc("financeLabels.income"),
    expenses: tc("financeLabels.expenses"),
    result: tc("financeLabels.result"),
    toDate: tc("financeLabels.toDate"),
    projected: tc("financeLabels.projected"),
    overdue: tc("financeLabels.overdue"),
    open: tc("financeLabels.open"),
    balance: tc("financeLabels.balance"),
    noData: tc("noData"),
  };

  useEffect(() => {
    let cancelled = false;
    setState("loading");
    browserApiFetch<FinanceCharts>("/api/statistics/finance-charts")
      .then((result) => {
        if (cancelled) return;
        setData(result);
        setState("ready");
      })
      .catch(() => {
        if (!cancelled) setState("hidden");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (state === "hidden") return null;
  if (state === "loading" || !data) return <div className="muted chart-state">{tc("loading")}</div>;
  return <FinanceChart chartType={chartType} data={data} labels={labels} locale={locale} />;
}
