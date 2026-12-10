import type { AssignmentSummary, SubmissionElementStatusEntry } from "@/types/api";

/**
 * Noch nicht eingereichte Elemente einer Abgabe nach Zeitfenster (Liste «Offen», 1.14). Zahlen vom
 * Backend (SubmissionService.outstanding_status): «open» = Fenster offen oder keines, «overdue» =
 * Fenster abgelaufen, «upcoming» = Fenster beginnt später. Erledigte Elemente zählen nie.
 */
export type OutstandingKind = "open" | "overdue" | "upcoming";

export type OutstandingChip = { kind: OutstandingKind; count: number; opensOn: string | null };

const ORDER: OutstandingKind[] = ["open", "overdue", "upcoming"];

/** Chips für die Liste, nur Zustände mit mindestens einem Element; leer für abgeschlossene Abgaben. */
export function outstandingChips(summary: AssignmentSummary | undefined, completed = false): OutstandingChip[] {
  const outstanding = summary?.outstanding;
  if (completed || !outstanding) return [];
  return ORDER.filter((kind) => outstanding[kind] > 0).map((kind) => ({
    kind,
    count: outstanding[kind],
    opensOn: kind === "upcoming" ? outstanding.next_opens_on : null,
  }));
}

/** Heute in Schweizer Zeit als ISO-Datum, wie das Backend (local_today) die Fenster bewertet. */
export function swissTodayIso(now: Date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Zurich", year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
}

/**
 * Zustand eines Elements für den Filter der Elementliste; null = eingereicht bzw. geschlossen.
 * Gleiche Regel wie das Backend: Fensterende am Tag selbst noch offen, «nach dem Ende offen
 * halten» und fehlendes Fenster nie überfällig.
 */
export function elementOutstanding(
  element: Pick<SubmissionElementStatusEntry, "status" | "window_start" | "window_end">,
  todayIso: string,
  keepOpen = false,
): OutstandingKind | null {
  if (element.status === "submitted" || element.status === "closed") return null;
  const start = element.window_start ? element.window_start.slice(0, 10) : null;
  const end = element.window_end ? element.window_end.slice(0, 10) : null;
  if (start && todayIso < start) return "upcoming";
  if (end && todayIso > end && !keepOpen) return "overdue";
  return "open";
}

/** «TT.MM.» aus einem ISO-Datum (festes Format wie DateInput, keine Sprachfrage). */
export function dayMonthShort(iso: string): string {
  const [, month, day] = iso.slice(0, 10).split("-");
  return month && day ? `${day}.${month}.` : iso;
}

/** Ganze Tage von `todayIso` bis `iso` (beide ISO-Daten, Kalendertage; negativ = vorbei). */
export function daysUntil(iso: string, todayIso: string): number {
  const toUtc = (value: string) => {
    const [year, month, day] = value.slice(0, 10).split("-").map(Number);
    return Date.UTC(year, month - 1, day);
  };
  return Math.round((toUtc(iso) - toUtc(todayIso)) / 86_400_000);
}

/** Tage bis zum nächsten Schliessen eines offenen, noch leeren Abgabefelds (null = keines, vorbei
 * oder abgeschlossen). Grundlage für «Nächster Anlass schliesst in N Tagen» (1.14). */
export function nextClosesInDays(summary: AssignmentSummary | undefined, todayIso: string, completed = false): number | null {
  const next = summary?.outstanding?.next_closes_on;
  if (completed || !next) return null;
  const days = daysUntil(next, todayIso);
  return days >= 0 ? days : null;
}

/** Bis so viele fehlende Abgabefelder heisst es «N fehlt noch». */
export const FEW_MISSING_MAX = 3;

/**
 * «N fehlt noch»: nur wenn nichts mehr später öffnet und nur noch wenige Abgabefelder offen oder
 * überfällig sind (sonst sagen die Zähler genug). null = keine solche Zeile.
 */
export function missingCount(summary: AssignmentSummary | undefined, completed = false): number | null {
  const outstanding = summary?.outstanding;
  if (completed || !outstanding || outstanding.upcoming > 0) return null;
  const missing = outstanding.open + outstanding.overdue;
  return missing > 0 && missing <= FEW_MISSING_MAX ? missing : null;
}

/** Zustand eines Abgabefelds für den Status-Text der Elementliste (1.14). */
export type ElementStateKind = "submitted" | "closed" | OutstandingKind;

export function elementStateKind(
  element: Pick<SubmissionElementStatusEntry, "status" | "window_start" | "window_end">,
  todayIso: string,
  keepOpen = false,
): ElementStateKind {
  if (element.status === "closed") return "closed";
  if (element.status === "submitted") return "submitted";
  return elementOutstanding(element, todayIso, keepOpen) ?? "open";
}

/** «Diese Personen können nicht einreichen, weil sie kein Login haben: …» (nur intern, 1.14).
 * `t` aus dem Namespace submissionAssignments; zeigt höchstens die mitgelieferten Namen. */
export function cannotSubmitText(
  t: (key: string, values?: Record<string, string | number>) => string,
  count: number,
  names: string[],
): string {
  const more = count - names.length;
  return more > 0
    ? t("cards.cannotSubmitNamesMore", { names: names.join(", "), count: more })
    : t("cards.cannotSubmitNames", { names: names.join(", ") });
}
