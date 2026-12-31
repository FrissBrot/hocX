/**
 * Heutiges Datum in Schweizer Zeit (ISO, JJJJ-MM-TT). `new Date().toISOString().slice(0, 10)` liefert
 * den UTC-Tag und damit zwischen 00:00 und 01:00/02:00 Uhr den Vortag – falsch für Standarddatum,
 * `max` von Datumsfeldern und «überfällig seit».
 */
export function todayIsoZurich(now: Date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Zurich", year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
}
