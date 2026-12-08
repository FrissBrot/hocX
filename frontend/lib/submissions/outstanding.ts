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
