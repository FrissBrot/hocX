/**
 * Returns the start year of the cycle that contains the given ISO date string.
 *
 * A cycle runs from the day after (resetMonth, resetDay) to that same date in
 * the following year.  Example: resetMonth=7, resetDay=31 → cycle runs Aug 1 – Jul 31.
 *
 *   "2025-08-01", 7, 31  → 2025  (new cycle started Aug 1)
 *   "2025-07-31", 7, 31  → 2024  (still in the previous cycle)
 */
export function getCycleYear(isoDate: string, resetMonth: number, resetDay: number): number {
  if (!isoDate) return new Date().getFullYear();
  const d = new Date(isoDate + "T00:00:00");
  const year = d.getFullYear();
  // Wie get_cycle_year im Backend: Start = Tag nach dem Stichtag. Bei Stichtag 31.12. fällt der
  // Start auf den 01.01. des Folgejahres (Zyklusjahr = Jahr des Datums).
  const boundary = d <= resetBoundary(year, resetMonth, resetDay) ? resetBoundary(year - 1, resetMonth, resetDay) : resetBoundary(year, resetMonth, resetDay);
  return new Date(boundary.getFullYear(), boundary.getMonth(), boundary.getDate() + 1).getFullYear();
}

/**
 * Stichtag im Jahr `year`. Gibt es den Tag im Monat nicht (29.02. ausserhalb von Schaltjahren,
 * 31.04., 30.02.), gilt der letzte Tag des Monats - wie `reset_boundary()` in
 * backend/app/core/cycle_utils.py. `new Date(year, 1, 29)` würde sonst in den März überlaufen
 * und Termine um den Monatswechsel einem anderen Zyklusjahr zuordnen als das Backend.
 */
function resetBoundary(year: number, resetMonth: number, resetDay: number): Date {
  const lastDayOfMonth = new Date(year, resetMonth, 0).getDate();
  return new Date(year, resetMonth - 1, Math.min(resetDay, lastDayOfMonth));
}

export function formatCycleName(pattern: string | null | undefined, cycleYear: number): string {
  if (!pattern) return `${cycleYear}/${cycleYear + 1}`;
  return pattern
    .replace(/\[cy_end\]|\{cy_end\}/g, String(cycleYear + 1))
    .replace(/\[cy\]|\{cy\}/g, String(cycleYear));
}

type CycleFilterConfig = { id: string; reset_month: number; reset_day: number };
type CycleFilterAssignment = { cycle_config_id: string; cycle_year: number };

/**
 * Zyklus-Filter für Termine (z. B. automatische Matrix-Spalten): Ein Termin passt, wenn er
 * dem Zyklus `config` im Zyklusjahr «Zyklus von referenceDate + offset» zugeordnet ist.
 * Ohne Zyklus (`config` null) wird nicht gefiltert.
 */
export function eventMatchesCycleFilter(
  assignments: CycleFilterAssignment[] | null | undefined,
  config: CycleFilterConfig | null | undefined,
  referenceDate: string,
  offset: number
): boolean {
  if (!config) return true;
  const targetYear = getCycleYear(referenceDate, config.reset_month, config.reset_day) + offset;
  return (assignments ?? []).some((a) => a.cycle_config_id === config.id && a.cycle_year === targetYear);
}

/**
 * Termin-Liste: Ein Termin gehört zur aktuellen oder einer späteren Periode, wenn sein Ende
 * (bzw. Datum) nicht vor dem Zyklusjahr `currentYear` liegt oder er ausdrücklich einer
 * aktuellen/späteren Periode des Zyklus zugeordnet ist. Frühere Zyklen sind nur optional sichtbar.
 */
export function isEventInOrAfterCycleYear(
  startDate: string,
  endDate: string,
  assignments: CycleFilterAssignment[] | null | undefined,
  config: CycleFilterConfig,
  currentYear: number
): boolean {
  if (getCycleYear(endDate || startDate, config.reset_month, config.reset_day) >= currentYear) return true;
  return (assignments ?? []).some((a) => a.cycle_config_id === config.id && a.cycle_year >= currentYear);
}
