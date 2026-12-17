"use client";

// Finanz-Diagramme (FD, 1.18): Recharts-Darstellung der fünf Diagramme aus GET
// /statistics/finance-charts. Eigene Datei, damit sie per next/dynamic erst geladen wird, wenn der
// Finanzbereich der Statistikseite oder ein Protokoll-Block ein Diagramm zeichnet - Recharts bleibt
// aus dem Haupt-Bundle (Bundle-Budget). Farben aus den --chart-*-/Status-Tokens (Hausfarben,
// Hell+Dunkel geprüft); Beträge in Rappen, Anzeige über den Währungsformatierer. Nur Aggregate, nie
// Personendaten. FinanceChart zeichnet genau ein Diagramm (Protokoll-Block), FinanceChartsPreview
// alle fünf (Statistikseite). Die Beschriftungen kommen als `labels` vom Aufrufer (jede Route aus
// ihrem eigenen Übersetzungs-Bereich; der Baustein selbst bindet keinen Namespace).
import type { useTranslations } from "next-intl";
import {
  Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";

import type { FinanceCharts } from "@/types/api";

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

/** Alle fünf Diagramme untereinander (Statistikseite, Bereich Finanzen). */
export function FinanceChartsPreview({ data, t, locale }: { data: FinanceCharts; t: T; locale: string }) {
  const labels = labelsFromStatistics(t);
  return (
    <div className="fd-charts">
      {ALL_TYPES.map((type) => {
        if (type === "finance_projection" && !data.projection) return null;
        return (
          <div key={type} className="fd-chart-panel">
            <h4 className="fd-chart-title">{t(TITLE_KEY[type])}</h4>
            <FinanceChart chartType={type} data={data} labels={labels} locale={locale} />
          </div>
        );
      })}
    </div>
  );
}
