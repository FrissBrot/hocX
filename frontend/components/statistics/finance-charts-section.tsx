"use client";

// Finanz-Diagramme (FD, 1.18) im Bereich Finanzen der Statistikseite. Interaktiv, Recharts erst bei
// Bedarf nachgeladen (next/dynamic -> Bundle-Budget). Buch-Umschalter und, bei mehreren double-
// Büchern, eine konsolidierte Sicht (wie die F3-Berichte). Datenquelle: GET
// /statistics/finance-charts (Recht finances.read + Feature finance; sonst blendet sich der Bereich
// still aus). Nur Aggregate, nie Personendaten.
import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { useLocale, useTranslations } from "next-intl";

import { browserApiFetch } from "@/lib/api/client";
import { Select } from "@/components/ui/select";
import { HelpPopover } from "@/components/ui/help-popover";
import type { FinanceCharts } from "@/types/api";

const CONSOLIDATED = "__consolidated__";

const FinanceChartsPreview = dynamic(
  () => import("./finance-charts-preview").then((m) => m.FinanceChartsPreview),
  { ssr: false },
);

function queryFor(selection: string): string {
  if (selection === CONSOLIDATED) return "?consolidated=1";
  if (selection) return `?book=${encodeURIComponent(selection)}`;
  return "";
}

export function FinanceChartsSection() {
  const t = useTranslations("statistics");
  const locale = useLocale();
  const [selection, setSelection] = useState("");
  const [data, setData] = useState<FinanceCharts | null>(null);
  const [failed, setFailed] = useState(false);
  const [hidden, setHidden] = useState(false);

  useEffect(() => {
    // Recharts parallel zu den Daten holen, damit die Diagramme nicht später erscheinen.
    void import("./finance-charts-preview");
  }, []);

  useEffect(() => {
    let cancelled = false;
    setFailed(false);
    browserApiFetch<FinanceCharts>(`/api/statistics/finance-charts${queryFor(selection)}`)
      .then((result) => {
        if (cancelled) return;
        setData(result);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        // 403 (kein Recht/kein Feature): Bereich still ausblenden, statt einen Fehler zu zeigen.
        const status = (error as { status?: number } | null)?.status;
        if (status === 403 || status === 404) setHidden(true);
        else setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [selection]);

  if (hidden) return null;

  const doubleBooks = data?.books.filter((b) => b.method === "double") ?? [];
  const showConsolidated = doubleBooks.length > 1;
  const showBookSwitcher = (data?.books.length ?? 0) > 1;

  return (
    <section className="stats-section" data-testid="finance-charts-section" data-help-id="statistics.finance_charts">
      <div className="stats-section-header">
        <div className="stats-section-heading">
          <h2 className="stats-section-title">
            {t("financeCharts.title")}{" "}
            <HelpPopover topic={t("financeCharts.title")} docs={{ page: "statistik", anchor: "finanzdiagramme" }}>
              {t("financeCharts.intro")}
            </HelpPopover>
          </h2>
          <span className="stats-section-intro">{t("financeCharts.intro")}</span>
        </div>
        {showBookSwitcher && (
          <label className="stats-finance-book-switch">
            <span className="u-text-xs muted">{t("financeCharts.book")}</span>
            <Select value={selection} onChange={(e) => setSelection(e.target.value)}>
              {data?.books.map((b) => (
                <option key={b.id} value={b.is_default ? "" : b.id}>{b.name}</option>
              ))}
              {showConsolidated && <option value={CONSOLIDATED}>{t("financeCharts.consolidated")}</option>}
            </Select>
          </label>
        )}
      </div>
      <div className="card stats-panel">
        {failed ? (
          <p className="stats-no-data">{t("financeCharts.failed")}</p>
        ) : data ? (
          <FinanceChartsPreview data={data} t={t} locale={locale} />
        ) : (
          <p className="muted fd-chart-empty">{t("financeCharts.loading")}</p>
        )}
      </div>
    </section>
  );
}
