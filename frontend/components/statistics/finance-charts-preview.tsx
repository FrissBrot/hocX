"use client";

// Finanz-Diagramme (FD, 1.18): Recharts-Darstellung der fünf Diagramme aus GET
// /statistics/finance-charts. Eigene Datei, damit sie per next/dynamic erst geladen wird, wenn der
// Finanzbereich der Statistikseite oder ein Protokoll-Block ein Diagramm zeichnet - Recharts bleibt
// aus dem Haupt-Bundle (Bundle-Budget). Farben aus den --chart-*-/Status-Tokens (Hausfarben,
// Hell+Dunkel geprüft); Beträge in Rappen, Anzeige über den Währungsformatierer. Nur Aggregate, nie
// Personendaten. FinanceChart zeichnet genau ein Diagramm (Protokoll-Block), FinanceChartsPreview
// alle fünf (Statistikseite). Die Beschriftungen kommen als `labels` vom Aufrufer (jede Route aus
// ihrem eigenen Übersetzungs-Bereich; der Baustein selbst bindet keinen Namespace).
import { useState } from "react";
import type { useTranslations } from "next-intl";
import {
  Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";

import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import type { FinanceCharts } from "@/types/api";
import type { FinanceYears } from "@/types/finance-archive";

type T = ReturnType<typeof useTranslations>;

export type FinanceChartType =
  | "finance_group_year"
  | "finance_month_trend"
  | "finance_projection"
  | "finance_open_items"
  | "finance_account_balance";

export type FinanceChartLabels = {
  current: string;
  prior: string;
  income: string;
  expenses: string;
  result: string;
  toDate: string;
  projected: string;
  overdue: string;
  open: string;
  balance: string;
  noData: string;
};

const COLORS = {
  current: "var(--chart-1)",
  prior: "var(--chart-2)",
  result: "var(--chart-3)",
  overdue: "var(--danger)",
  open: "var(--warning)",
  balance: "var(--chart-1)",
};

const H = 240;
const legendStyle = { fontSize: "var(--text-xs)" } as const;

function money(currency: string, locale: string) {
  const fmt = new Intl.NumberFormat(`${locale}-CH`, { style: "currency", currency, maximumFractionDigits: 0 });
  return (rappen: number) => fmt.format((rappen || 0) / 100);
}

function monthLabel(month: string, locale: string): string {
  const [y, mo] = month.split("-");
  return new Date(Number(y), Number(mo) - 1, 1).toLocaleDateString(`${locale}-CH`, { month: "short", year: "2-digit" });
}

function NoData({ labels }: { labels: FinanceChartLabels }) {
  return <p className="muted fd-chart-empty">{labels.noData}</p>;
}

/** Textalternative (hocX 2.0, Chart-Regeln): die dargestellten Reihen, nie Einzelwerte mit Personenbezug. */
function summaryFor(chartType: FinanceChartType, data: FinanceCharts, labels: FinanceChartLabels): string {
  const cur = data.group_year.current_label ?? labels.current;
  const prior = data.group_year.prior_label ?? labels.prior;
  switch (chartType) {
    case "finance_group_year":
    case "finance_month_trend":
      return `${cur}, ${prior}`;
    case "finance_projection":
      return `${labels.toDate}, ${labels.projected}`;
    case "finance_open_items":
      return `${labels.overdue}, ${labels.open}`;
    case "finance_account_balance":
      return labels.balance;
  }
}

function ChartBody({ chartType, data, labels, locale }: { chartType: FinanceChartType; data: FinanceCharts; labels: FinanceChartLabels; locale: string }) {
  const fmt = money(data.currency, locale);
  const currentLabel = data.group_year.current_label ?? labels.current;
  const priorLabel = data.group_year.prior_label ?? labels.prior;
  const hasPrior = data.group_year.prior_label != null;

  if (chartType === "finance_group_year") {
    const groups = [...data.group_year.income, ...data.group_year.expense].map((g) => ({ name: g.name, current: g.current_rappen, prior: g.prior_rappen }));
    if (groups.length === 0) return <NoData labels={labels} />;
    return (
      <ResponsiveContainer width="100%" height={Math.max(H, groups.length * 32)}>
        <BarChart layout="vertical" data={groups} barSize={9} barGap={2}>
          <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" horizontal={false} />
          <XAxis type="number" tick={{ fontSize: 10 }} stroke="var(--muted)" tickFormatter={fmt} />
          <YAxis type="category" dataKey="name" width={120} tick={{ fontSize: 10 }} stroke="var(--muted)" />
          <Tooltip formatter={(value) => fmt(Number(value))} />
          <Legend iconSize={10} wrapperStyle={legendStyle} />
          <Bar dataKey="current" name={currentLabel} fill={COLORS.current} radius={[0, 4, 4, 0]} />
          {hasPrior && <Bar dataKey="prior" name={priorLabel} fill={COLORS.prior} radius={[0, 4, 4, 0]} />}
        </BarChart>
      </ResponsiveContainer>
    );
  }

  if (chartType === "finance_month_trend") {
    const trend = data.month_trend.map((p) => ({ month: monthLabel(p.month, locale), current: p.current_net_rappen, prior: p.prior_net_rappen ?? null }));
    if (trend.length === 0) return <NoData labels={labels} />;
    return (
      <ResponsiveContainer width="100%" height={H}>
        <LineChart data={trend}>
          <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
          <XAxis dataKey="month" tick={{ fontSize: 10 }} stroke="var(--muted)" />
          <YAxis tick={{ fontSize: 10 }} stroke="var(--muted)" width={56} tickFormatter={fmt} />
          <Tooltip formatter={(value) => fmt(Number(value))} />
          <Legend iconSize={10} wrapperStyle={legendStyle} />
          <Line type="monotone" dataKey="current" name={currentLabel} stroke={COLORS.current} strokeWidth={2} dot={false} />
          {hasPrior && <Line type="monotone" dataKey="prior" name={priorLabel} stroke={COLORS.prior} strokeWidth={2} strokeDasharray="4 3" dot={false} connectNulls />}
        </LineChart>
      </ResponsiveContainer>
    );
  }

  if (chartType === "finance_projection") {
    const proj = data.projection;
    if (!proj) return <NoData labels={labels} />;
    const projData = [
      { name: labels.income, toDate: proj.income_to_date_rappen, projected: proj.income_projected_rappen },
      { name: labels.expenses, toDate: proj.expense_to_date_rappen, projected: proj.expense_projected_rappen },
      { name: labels.result, toDate: proj.result_to_date_rappen, projected: proj.result_projected_rappen },
    ];
    return (
      <ResponsiveContainer width="100%" height={H}>
        <BarChart data={projData} barSize={18} barGap={4}>
          <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
          <XAxis dataKey="name" tick={{ fontSize: 10 }} stroke="var(--muted)" />
          <YAxis tick={{ fontSize: 10 }} stroke="var(--muted)" width={56} tickFormatter={fmt} />
          <Tooltip formatter={(value) => fmt(Number(value))} />
          <Legend iconSize={10} wrapperStyle={legendStyle} />
          <Bar dataKey="toDate" name={labels.toDate} fill={COLORS.prior} radius={[4, 4, 0, 0]} />
          <Bar dataKey="projected" name={labels.projected} fill={COLORS.current} radius={[4, 4, 0, 0]} />
        </BarChart>
      </ResponsiveContainer>
    );
  }

  if (chartType === "finance_open_items") {
    const items = data.open_items.map((p) => ({ month: monthLabel(p.month, locale), overdue: p.overdue_rappen, open: p.open_rappen }));
    if (items.length === 0) return <NoData labels={labels} />;
    return (
      <ResponsiveContainer width="100%" height={H}>
        <BarChart data={items} barSize={16}>
          <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
          <XAxis dataKey="month" tick={{ fontSize: 10 }} stroke="var(--muted)" />
          <YAxis tick={{ fontSize: 10 }} stroke="var(--muted)" width={56} tickFormatter={fmt} />
          <Tooltip formatter={(value) => fmt(Number(value))} />
          <Legend iconSize={10} wrapperStyle={legendStyle} />
          <Bar dataKey="overdue" name={labels.overdue} stackId="a" fill={COLORS.overdue} />
          <Bar dataKey="open" name={labels.open} stackId="a" fill={COLORS.open} radius={[4, 4, 0, 0]} />
        </BarChart>
      </ResponsiveContainer>
    );
  }

  // finance_account_balance
  const balances = data.account_balances.map((p) => ({ name: p.book_name ? `${p.book_name}: ${p.account_name}` : p.account_name, balance: p.balance_rappen }));
  if (balances.length === 0) return <NoData labels={labels} />;
  return (
    <ResponsiveContainer width="100%" height={Math.max(H, balances.length * 34)}>
      <BarChart layout="vertical" data={balances} barSize={16}>
        <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" horizontal={false} />
        <XAxis type="number" tick={{ fontSize: 10 }} stroke="var(--muted)" tickFormatter={fmt} />
        <YAxis type="category" dataKey="name" width={140} tick={{ fontSize: 10 }} stroke="var(--muted)" />
        <Tooltip formatter={(value) => fmt(Number(value))} />
        <Bar dataKey="balance" name={labels.balance} fill={COLORS.balance} radius={[0, 4, 4, 0]} />
      </BarChart>
    </ResponsiveContainer>
  );
}

/** Ein einzelnes Finanz-Diagramm (Protokoll-Block «Diagramm»). */
export function FinanceChart({ chartType, data, labels, locale }: { chartType: FinanceChartType; data: FinanceCharts; labels: FinanceChartLabels; locale: string }) {
  return (
    <div role="img" aria-label={summaryFor(chartType, data, labels)}>
      <ChartBody chartType={chartType} data={data} labels={labels} locale={locale} />
    </div>
  );
}

/** Beschriftungen aus einem Übersetzer mit financeCharts.*-Schlüsseln (Statistik-Bereich). */
export function labelsFromStatistics(t: T): FinanceChartLabels {
  return {
    current: t("financeCharts.current"),
    prior: t("financeCharts.prior"),
    income: t("financeCharts.income"),
    expenses: t("financeCharts.expenses"),
    result: t("financeCharts.result"),
    toDate: t("financeCharts.toDate"),
    projected: t("financeCharts.projected"),
    overdue: t("financeCharts.overdue"),
    open: t("financeCharts.open"),
    balance: t("financeCharts.balance"),
    noData: t("financeCharts.noData"),
  };
}

const TITLE_KEY: Record<FinanceChartType, string> = {
  finance_group_year: "financeCharts.groupYearTitle",
  finance_month_trend: "financeCharts.monthTrendTitle",
  finance_projection: "financeCharts.projectionTitle",
  finance_open_items: "financeCharts.openItemsTitle",
  finance_account_balance: "financeCharts.balanceTitle",
};

const ALL_TYPES: FinanceChartType[] = [
  "finance_group_year", "finance_month_trend", "finance_projection", "finance_open_items", "finance_account_balance",
];

// ── Aufklappbare Wertetabelle und «Auffälligkeiten»-Markierung (FD-Feinschliff 1.18, Mockup Nr. 50)
// Rein darstellend auf denselben Aggregat-Daten wie die Diagramme; hocX rechnet, nicht das Modell.
// Nur in der Statistik-Sicht (FinanceChartsPreview); der Protokoll-Block (FinanceChart) bleibt gleich.

/** Prozent-Veränderung einer Gruppe als auffällig (deutlich), wenn sie ±50 % oder mehr beträgt. */
const SIGNIFICANT_CHANGE = 0.5;

function percentFormatter(locale: string): Intl.NumberFormat {
  return new Intl.NumberFormat(`${locale}-CH`, { style: "percent", minimumFractionDigits: 1, maximumFractionDigits: 1, signDisplay: "exceptZero" });
}

/** Gibt es für diesen Diagrammtyp Werte, die eine Tabelle füllen? */
function hasTableData(chartType: FinanceChartType, data: FinanceCharts): boolean {
  switch (chartType) {
    case "finance_group_year": return data.group_year.income.length + data.group_year.expense.length > 0;
    case "finance_month_trend": return data.month_trend.length > 0;
    case "finance_projection": return data.projection != null;
    case "finance_open_items": return data.open_items.length > 0;
    case "finance_account_balance": return data.account_balances.length > 0;
  }
}

/** Veränderung laufendes Jahr ↔ Vorjahr: Prozentwert plus, bei deutlicher Änderung, eine Markierung. */
function ChangeCell({ current, prior, locale, t }: { current: number; prior: number; locale: string; t: T }) {
  if (prior === 0) {
    if (current === 0) return <span className="muted">–</span>;
    return <Badge variant="info">{t("financeCharts.changeNew")}</Badge>;
  }
  const ratio = (current - prior) / Math.abs(prior);
  const significant = Math.abs(ratio) >= SIGNIFICANT_CHANGE;
  return (
    <span className="fd-chart-change">
      <span className="num">{percentFormatter(locale).format(ratio)}</span>
      {significant ? (
        <Badge variant="warning">{ratio > 0 ? t("financeCharts.changeUp") : t("financeCharts.changeDown")}</Badge>
      ) : null}
    </span>
  );
}

/** Die Werte eines Diagramms als Tabelle (Design-Baustein DataTable), mit Veränderung je Gruppe. */
function ValueTable({ chartType, data, labels, locale, t }: { chartType: FinanceChartType; data: FinanceCharts; labels: FinanceChartLabels; locale: string; t: T }) {
  const fmt = money(data.currency, locale);
  const currentLabel = data.group_year.current_label ?? labels.current;
  const priorLabel = data.group_year.prior_label ?? labels.prior;
  const hasPrior = data.group_year.prior_label != null;

  if (chartType === "finance_group_year") {
    const groups = [...data.group_year.income, ...data.group_year.expense];
    return (
      <DataTable
        density="compact"
        columns={[
          t("financeCharts.colGroup"),
          { key: "cur", label: currentLabel, numeric: true },
          ...(hasPrior ? [{ key: "prior", label: priorLabel, numeric: true }, t("financeCharts.colChange")] : []),
        ]}
      >
        {groups.map((g) => (
          <tr key={`${g.name}-${g.number ?? ""}`}>
            <td>{g.name}</td>
            <td className="num num-end">{fmt(g.current_rappen)}</td>
            {hasPrior ? <td className="num num-end">{fmt(g.prior_rappen)}</td> : null}
            {hasPrior ? <td><ChangeCell current={g.current_rappen} prior={g.prior_rappen} locale={locale} t={t} /></td> : null}
          </tr>
        ))}
      </DataTable>
    );
  }

  if (chartType === "finance_month_trend") {
    const hasTrendPrior = data.month_trend.some((p) => p.prior_net_rappen != null);
    return (
      <DataTable
        density="compact"
        columns={[
          t("financeCharts.colMonth"),
          { key: "cur", label: currentLabel, numeric: true },
          ...(hasTrendPrior ? [{ key: "prior", label: priorLabel, numeric: true }] : []),
        ]}
      >
        {data.month_trend.map((p) => (
          <tr key={p.month}>
            <td>{monthLabel(p.month, locale)}</td>
            <td className="num num-end">{fmt(p.current_net_rappen)}</td>
            {hasTrendPrior ? <td className="num num-end">{p.prior_net_rappen != null ? fmt(p.prior_net_rappen) : "–"}</td> : null}
          </tr>
        ))}
      </DataTable>
    );
  }

  if (chartType === "finance_projection" && data.projection) {
    const p = data.projection;
    const projRows = [
      { name: labels.income, toDate: p.income_to_date_rappen, projected: p.income_projected_rappen },
      { name: labels.expenses, toDate: p.expense_to_date_rappen, projected: p.expense_projected_rappen },
      { name: labels.result, toDate: p.result_to_date_rappen, projected: p.result_projected_rappen },
    ];
    return (
      <DataTable
        density="compact"
        columns={["", { key: "toDate", label: labels.toDate, numeric: true }, { key: "projected", label: labels.projected, numeric: true }]}
      >
        {projRows.map((r) => (
          <tr key={r.name}>
            <td>{r.name}</td>
            <td className="num num-end">{fmt(r.toDate)}</td>
            <td className="num num-end">{fmt(r.projected)}</td>
          </tr>
        ))}
      </DataTable>
    );
  }

  if (chartType === "finance_open_items") {
    return (
      <DataTable
        density="compact"
        columns={[t("financeCharts.colMonth"), { key: "overdue", label: labels.overdue, numeric: true }, { key: "open", label: labels.open, numeric: true }]}
      >
        {data.open_items.map((p) => (
          <tr key={p.month}>
            <td>{monthLabel(p.month, locale)}</td>
            <td className="num num-end">{fmt(p.overdue_rappen)}</td>
            <td className="num num-end">{fmt(p.open_rappen)}</td>
          </tr>
        ))}
      </DataTable>
    );
  }

  // finance_account_balance
  return (
    <DataTable density="compact" columns={[t("financeCharts.colAccount"), { key: "balance", label: labels.balance, numeric: true }]}>
      {data.account_balances.map((p) => (
        <tr key={`${p.book_name ?? ""}-${p.account_name}`}>
          <td>{p.book_name ? `${p.book_name}: ${p.account_name}` : p.account_name}</td>
          <td className="num num-end">{fmt(p.balance_rappen)}</td>
        </tr>
      ))}
    </DataTable>
  );
}

/** Alle fünf Diagramme untereinander (Statistikseite, Bereich Finanzen). */
export function FinanceChartsPreview({ data, t, locale }: { data: FinanceCharts; t: T; locale: string }) {
  const labels = labelsFromStatistics(t);
  const [openTables, setOpenTables] = useState<Set<FinanceChartType>>(new Set());
  const toggleTable = (type: FinanceChartType) =>
    setOpenTables((prev) => {
      const next = new Set(prev);
      if (next.has(type)) next.delete(type);
      else next.add(type);
      return next;
    });
  return (
    <div className="fd-charts">
      {ALL_TYPES.map((type) => {
        if (type === "finance_projection" && !data.projection) return null;
        const open = openTables.has(type);
        const showTable = hasTableData(type, data);
        return (
          <div key={type} className="fd-chart-panel">
            <h4 className="fd-chart-title">{t(TITLE_KEY[type])}</h4>
            <FinanceChart chartType={type} data={data} labels={labels} locale={locale} />
            {showTable ? (
              <div className="fd-chart-values">
                <button type="button" className="fd-chart-values-toggle" aria-expanded={open} onClick={() => toggleTable(type)}>
                  <ActionIcon name={open ? "chevronDown" : "chevronRight"} />
                  {t("financeCharts.valuesTable")}
                </button>
                {open ? <ValueTable chartType={type} data={data} labels={labels} locale={locale} t={t} /> : null}
              </div>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

// ── Jahresvergleich über die Jahre, mit Archivjahren (1.19 B0, Mockup Nr. 89) ───────────────────────
// Archivjahre (Import, ungeprüft) stehen als eigene Balken neben den Jahren der Buchhaltung, nie damit verschmolzen,
// und sind nicht nur über die Farbe unterscheidbar: schraffiert, gestrichelter Rand, Achsenbeschriftung «… (Archiv)»
// und Legende «Archiv, ungeprüft». Werte als Tabelle für Screenreader und Kontrolle.

export type FinanceYearsLabels = {
  year: string; income: string; expenses: string; archive: string; archiveTick: (label: string) => string; noData: string;
};

const ARCHIVE_STROKE = "4 2";

export function FinanceYearsChart({ data, labels, locale, ariaLabel }: {
  data: FinanceYears; labels: FinanceYearsLabels; locale: string; ariaLabel: string;
}) {
  if (data.years.length === 0) return <p className="muted fd-chart-empty">{labels.noData}</p>;
  const fmt = money(data.currency, locale);
  const rows = data.years.map((point, index) => ({
    key: `${point.source}-${point.start}-${index}`,
    name: point.source === "archive" ? labels.archiveTick(point.label) : point.label,
    income: point.income_rappen,
    expense: point.expense_rappen,
    archive: point.source === "archive",
  }));
  const hasArchive = rows.some((row) => row.archive);
  return (
    <div className="fd-years" role="img" aria-label={ariaLabel}>
      <ResponsiveContainer width="100%" height={H}>
        <BarChart data={rows}>
          <defs>
            <pattern id="fd-archive-income" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="6" height="6" fill="var(--panel-solid)" />
              <line x1="0" y1="0" x2="0" y2="6" stroke={COLORS.current} strokeWidth="3" />
            </pattern>
            <pattern id="fd-archive-expense" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="6" height="6" fill="var(--panel-solid)" />
              <line x1="0" y1="0" x2="0" y2="6" stroke={COLORS.prior} strokeWidth="3" />
            </pattern>
          </defs>
          <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
          <XAxis dataKey="name" tick={{ fontSize: 10 }} stroke="var(--muted)" />
          <YAxis tickFormatter={fmt} tick={{ fontSize: 10 }} stroke="var(--muted)" width={80} />
          <Tooltip formatter={(value) => fmt(Number(value))} />
          <Bar dataKey="income" name={labels.income} fill={COLORS.current} radius={[4, 4, 0, 0]}>
            {rows.map((row) => (
              <Cell key={row.key} fill={row.archive ? "url(#fd-archive-income)" : COLORS.current}
                stroke={row.archive ? COLORS.current : undefined} strokeDasharray={row.archive ? ARCHIVE_STROKE : undefined} />
            ))}
          </Bar>
          <Bar dataKey="expense" name={labels.expenses} fill={COLORS.prior} radius={[4, 4, 0, 0]}>
            {rows.map((row) => (
              <Cell key={row.key} fill={row.archive ? "url(#fd-archive-expense)" : COLORS.prior}
                stroke={row.archive ? COLORS.prior : undefined} strokeDasharray={row.archive ? ARCHIVE_STROKE : undefined} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
      <ul className="chart-legend fd-years-legend">
        <li><span className="fd-swatch fd-swatch-income" aria-hidden="true" />{labels.income}</li>
        <li><span className="fd-swatch fd-swatch-expense" aria-hidden="true" />{labels.expenses}</li>
        {hasArchive ? <li><span className="fd-swatch fd-swatch-archive" aria-hidden="true" />{labels.archive}</li> : null}
      </ul>
      <DataTable
        density="compact"
        columns={[
          { key: "year", label: labels.year },
          { key: "income", label: labels.income, numeric: true },
          { key: "expense", label: labels.expenses, numeric: true },
        ]}
      >
        {rows.map((row) => (
          <tr key={row.key}>
            <td>{row.name} {row.archive ? <Badge variant="warning">{labels.archive}</Badge> : null}</td>
            <td className="num num-end">{fmt(row.income)}</td>
            <td className="num num-end">{fmt(row.expense)}</td>
          </tr>
        ))}
      </DataTable>
    </div>
  );
}
