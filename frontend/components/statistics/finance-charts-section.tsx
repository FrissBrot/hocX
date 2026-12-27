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
import { Switch } from "@/components/ui/switch";
import type { FinanceCharts } from "@/types/api";
import type { FinanceYears } from "@/types/finance-archive";

const CONSOLIDATED = "__consolidated__";
const PERIODS = ["full", "q1", "q2", "q3", "q4"] as const;
type Period = (typeof PERIODS)[number];

const FinanceChartsPreview = dynamic(
  () => import("./finance-charts-preview").then((m) => m.FinanceChartsPreview),
  { ssr: false },
);
// Gleiches Modul (Recharts-Chunk) wie oben: Jahresvergleich über die Jahre mit Archivjahren (1.19 B0)
const FinanceYearsChart = dynamic(
  () => import("./finance-charts-preview").then((m) => m.FinanceYearsChart),
  { ssr: false },
);

// Gruppen-/Zeitraum-Filter (Mockup Nr. 50) gelten nur im Einzelbuch; in der konsolidierten Übersicht
// sind «Quartal/Gruppe» über Bücher mit verschiedenen Geschäftsjahren nicht eindeutig (das Backend
// weist sie dort auch ab). Darum werden sie bei «konsolidiert» ausgeblendet und nicht gesendet.
function queryFor(selection: string, group: string, period: Period): string {
  if (selection === CONSOLIDATED) return "?consolidated=1";
  const params = new URLSearchParams();
  if (selection) params.set("book", selection);
  if (group) params.set("group", group);
  if (period !== "full") params.set("period", period);
  const query = params.toString();
  return query ? `?${query}` : "";
}

export function FinanceChartsSection() {
  const t = useTranslations("statistics");
  const locale = useLocale();
  const [selection, setSelection] = useState("");
  const [group, setGroup] = useState("");
  const [period, setPeriod] = useState<Period>("full");
  const [data, setData] = useState<FinanceCharts | null>(null);
  const [failed, setFailed] = useState(false);
  const [hidden, setHidden] = useState(false);
  // Archivjahre (Finanz-Archiv, ungeprüft) sind standardmässig dabei und lassen sich ausblenden (Entscheid 27.12.)
  const [withArchive, setWithArchive] = useState(true);
  const [years, setYears] = useState<FinanceYears | null>(null);

  useEffect(() => {
    // Recharts parallel zu den Daten holen, damit die Diagramme nicht später erscheinen.
    void import("./finance-charts-preview");
  }, []);

  const consolidatedView = selection === CONSOLIDATED;
  // Filter nur im Einzelbuch senden; bei «konsolidiert» immer die Übersicht.
  const effectiveGroup = consolidatedView ? "" : group;
  const effectivePeriod: Period = consolidatedView ? "full" : period;

  useEffect(() => {
    let cancelled = false;
    setFailed(false);
    browserApiFetch<FinanceCharts>(`/api/statistics/finance-charts${queryFor(selection, effectiveGroup, effectivePeriod)}`)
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
  }, [selection, effectiveGroup, effectivePeriod]);

  useEffect(() => {
    if (selection === CONSOLIDATED) {
      setYears(null);
      return;
    }
    let cancelled = false;
    const params = new URLSearchParams();
    if (selection) params.set("book", selection);
    if (withArchive) params.set("archive", "true");
    browserApiFetch<FinanceYears>(`/api/statistics/finance-years?${params.toString()}`)
      .then((result) => {
        if (!cancelled) setYears(result);
      })
      .catch(() => {
        if (!cancelled) setYears(null);
      });
    return () => {
      cancelled = true;
    };
  }, [selection, withArchive]);

  if (hidden) return null;

  const doubleBooks = data?.books.filter((b) => b.method === "double") ?? [];
  const showConsolidated = doubleBooks.length > 1;
  const showBookSwitcher = (data?.books.length ?? 0) > 1;
  const availableGroups = consolidatedView ? [] : data?.groups ?? [];
  const showFilters = !consolidatedView && data != null;
  const incomeGroups = availableGroups.filter((g) => g.kind === "income");
  const expenseGroups = availableGroups.filter((g) => g.kind === "expense");
  const groupOption = (g: FinanceCharts["groups"][number]) => (
    <option key={g.id} value={g.id}>{`${g.depth > 0 ? "  " : ""}${g.number ? `${g.number} ` : ""}${g.name}`}</option>
  );

  const changeBook = (value: string) => {
    // Buchwechsel: die gewählte Gruppe gehört zum alten Buch (fremde public_id) → zurücksetzen.
    setSelection(value);
    setGroup("");
  };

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
        <div className="stats-finance-filters">
          {showBookSwitcher && (
            <label className="stats-finance-book-switch">
              <span className="u-text-xs muted">{t("financeCharts.book")}</span>
              <Select value={selection} onChange={(e) => changeBook(e.target.value)}>
                {data?.books.map((b) => (
                  <option key={b.id} value={b.is_default ? "" : b.id}>{b.name}</option>
                ))}
                {showConsolidated && <option value={CONSOLIDATED}>{t("financeCharts.consolidated")}</option>}
              </Select>
            </label>
          )}
          {showFilters && availableGroups.length > 0 && (
            <label className="stats-finance-book-switch">
              <span className="u-text-xs muted">{t("financeCharts.group")}</span>
              <Select value={group} onChange={(e) => setGroup(e.target.value)}>
                <option value="">{t("financeCharts.allGroups")}</option>
                {incomeGroups.length > 0 && <optgroup label={t("financeCharts.income")}>{incomeGroups.map(groupOption)}</optgroup>}
                {expenseGroups.length > 0 && <optgroup label={t("financeCharts.expenses")}>{expenseGroups.map(groupOption)}</optgroup>}
              </Select>
            </label>
          )}
          {showFilters && (
            <label className="stats-finance-book-switch">
              <span className="u-text-xs muted">{t("financeCharts.period")}</span>
              <Select value={period} onChange={(e) => setPeriod(e.target.value as Period)}>
                {PERIODS.map((p) => (
                  <option key={p} value={p}>{t(`financeCharts.period_${p}`)}</option>
                ))}
              </Select>
            </label>
          )}
        </div>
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
      {years && years.years.length > 0 ? (
        <div className="card stats-panel fd-chart-panel" data-help-id="statistics.finance_years">
          <div className="stats-section-header">
            <h4 className="fd-chart-title">{t("financeCharts.yearsTitle")}</h4>
            {years.has_archive ? (
              <Switch checked={withArchive} onChange={setWithArchive} label={t("financeCharts.includeArchive")}
                help={t("financeCharts.includeArchiveHelp")} />
            ) : null}
          </div>
          <FinanceYearsChart
            data={years}
            locale={locale}
            ariaLabel={t("financeCharts.yearsAria")}
            labels={{
              year: t("financeCharts.colYear"), income: t("financeCharts.income"), expenses: t("financeCharts.expenses"),
              archive: t("financeCharts.archiveLegend"), archiveTick: (label) => t("financeCharts.archiveTick", { year: label }),
              noData: t("financeCharts.noData"),
            }}
          />
        </div>
      ) : null}
    </section>
  );
}
