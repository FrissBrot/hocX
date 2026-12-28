import { swissDateToday } from "@/lib/utils/participant-membership";

/** Ob eine ausgestellte Rechnung überfällig ist: Fälligkeit liegt vor dem heutigen Schweizer Kalendertag
 * (nicht dem UTC-Tag, der zwischen Mitternacht und 01:00/02:00 einen Tag hinterherhinkt). */
export function isDueDatePassed(dueIso: string | null | undefined, now: Date = new Date()): boolean {
  return Boolean(dueIso) && String(dueIso) < swissDateToday(now);
}

/** Tage seit dem Fälligkeitsdatum (für «überfällig seit …»), nie negativ; «heute» in Schweizer Zeit. */
export function daysOverdue(dueIso: string, now: Date = new Date()): number {
  const due = new Date(`${dueIso}T00:00:00Z`).getTime();
  const today = new Date(`${swissDateToday(now)}T00:00:00Z`).getTime();
  return Math.max(0, Math.round((today - due) / 86_400_000));
}
