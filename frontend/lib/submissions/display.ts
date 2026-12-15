import type { AssignmentSummary, SubmissionAssignment, SubmissionElementStatusEntry } from "@/types/api";
import { formatDate } from "@/lib/utils/format";
import { elementOutstanding } from "@/lib/submissions/outstanding";

/**
 * Anzeige einer Abgabe in Alltagssprache (Design «hocX Abgaben neu», 1.15): eine Zeile aus Quelle
 * und Zeitraum ohne Fachbegriffe («Für jeden Anlass mit Tag «X» · Jeweils bis 14 Tage nach dem
 * Anlass»), die grosse Zahl «1 von 9» mit Nomen und die Filter der Detailseite.
 * `t` kommt immer aus dem Namespace `submissionAssignments`.
 */
type TFunc = (key: string, values?: Record<string, string | number>) => string;

type DisplayContext = {
  /** Listenname (aus den geladenen Listen oder vom Server mitgeliefert) */
  listName?: string | null;
};

/** Für wen: «Für jeden Anlass mit Tag «X»», «Für jeden Eintrag der Liste «Y»», «Einmalige Sammlung». */
export function assignmentAudience(assignment: SubmissionAssignment, t: TFunc, context: DisplayContext = {}): string {
  if (assignment.source_type === "events") {
    return assignment.tag_filter ? t("display.audience.eventsTagged", { tag: assignment.tag_filter }) : t("display.audience.events");
  }
  if (assignment.source_type === "list") {
    const name = context.listName ?? assignment.list_name ?? null;
    return name ? t("display.audience.listNamed", { name }) : t("display.audience.list");
  }
  const count = Math.max(1, assignment.manual_elements?.length ?? 0);
  return count === 1 ? t("display.audience.once") : t("display.audience.manual", { count });
}

/** Ende einer Einzelabgabe (ISO): der späteste Stichtag, solange jedes Element einen hat; sonst null
 * (ein Element ohne Stichtag bleibt offen, bis man es schliesst). */
function manualDeadline(assignment: SubmissionAssignment): string | null {
  const ends = (assignment.manual_elements ?? []).map((element) => element.window_end);
  if (ends.length === 0 || ends.some((value) => !value)) return null;
  return (ends as string[]).sort()[ends.length - 1];
}

/** Wann: «Jeweils bis 14 Tage nach dem Anlass», «Bis 04.07.2027», «Offen, bis du sie schliesst».
 * ``line``: kurze Form für die Zeile unter dem Titel («jeweils bis 14 Tage danach», Design
 * «Abgaben Karten», 1.17). */
export function assignmentTiming(assignment: SubmissionAssignment, t: TFunc, form: "full" | "line" = "full"): string {
  const key = form === "line" ? "display.timingLine" : "display.timing";
  if (assignment.source_type === "events") {
    // «ab dem Anlasstag» (0 Tage vorher) ist der Normalfall und wird nicht genannt
    const before = assignment.offset_days_before && assignment.offset_days_before > 0 ? assignment.offset_days_before : null;
    const after = assignment.offset_days_after;
    if (before !== null && after !== null) return t(`${key}.eventsBoth`, { before, after });
    if (after !== null) return t(`${key}.eventsAfter`, { after });
    if (before !== null) return t(`${key}.eventsBefore`, { before });
    if (assignment.offset_days_before === 0) return t(`${key}.eventsFromDay`);
    return t(`${key}.openUntilClosed`);
  }
  const deadline = assignment.source_type === "list" ? assignment.deadline : manualDeadline(assignment);
  return deadline ? t(`${key}.until`, { date: formatDate(deadline.slice(0, 10)) }) : t(`${key}.openUntilClosed`);
}

/** Die Zeile unter dem Titel: «Für wen · wann» (kurze Form). */
export function assignmentLine(assignment: SubmissionAssignment, t: TFunc, context: DisplayContext = {}): string {
  return `${assignmentAudience(assignment, t, context)} · ${assignmentTiming(assignment, t, "line")}`;
}

/** Erledigt für die grosse Zahl: geprüft, im Scan oder von Hand geschlossen (infizierte zählen nicht). */
export function doneTotal(summary: AssignmentSummary | undefined): { done: number; total: number } | null {
  if (!summary) return null;
  return { done: summary.submitted + summary.closed + summary.quarantine, total: summary.total };
}

/** Nomen unter der Zahl: «Anlässe mit Einreichung», «Einträge mit Einreichung», «Abgabefelder mit Einreichung». */
export function doneNoun(assignment: Pick<SubmissionAssignment, "source_type">, total: number, t: TFunc): string {
  return t("display.doneNoun", { source: assignment.source_type, count: total });
}

/** Filter der Detailseite: Fehlt (offen oder überfällig), Abgegeben (eingereicht oder geschlossen),
 * Noch nicht offen (Fenster beginnt später). */
export type ElementFilter = "all" | "missing" | "done" | "upcoming";

export function elementFilterKind(
  element: Pick<SubmissionElementStatusEntry, "status" | "window_start" | "window_end">,
  todayIso: string,
  keepOpen = false,
): Exclude<ElementFilter, "all"> {
  const kind = elementOutstanding(element, todayIso, keepOpen);
  if (kind === null) return "done";
  return kind === "upcoming" ? "upcoming" : "missing";
}

export function elementFilterCounts(
  elements: Pick<SubmissionElementStatusEntry, "status" | "window_start" | "window_end">[],
  todayIso: string,
  keepOpen = false,
): Record<ElementFilter, number> {
  const counts: Record<ElementFilter, number> = { all: elements.length, missing: 0, done: 0, upcoming: 0 };
  for (const element of elements) counts[elementFilterKind(element, todayIso, keepOpen)] += 1;
  return counts;
}
