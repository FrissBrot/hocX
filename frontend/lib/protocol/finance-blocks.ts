// Finanz-Diagramme (FD, 1.18): welche Diagrammarten des Protokoll-Blocks «Diagramm» Finanzzahlen der
// Organisation zeigen. Sie lesen ihre Daten aus GET /statistics/finance-charts (eine Datenquelle,
// buch-fähig), nicht aus der allgemeinen Statistik-Übersicht. Beim Abschluss heben sie die
// Klassifizierung auf mindestens «intern» (backend/app/services/protocol_classification.py).

/** Diagrammarten, die über services/finance_charts laufen (FinanceChart statt ChartPreview). */
export const FINANCE_CHART_TYPES: ReadonlySet<string> = new Set([
  "finance_group_year",
  "finance_month_trend",
  "finance_projection",
  "finance_open_items",
  "finance_account_balance",
]);

export function isFinanceChartType(chartType: string | null | undefined): boolean {
  return typeof chartType === "string" && FINANCE_CHART_TYPES.has(chartType);
}
