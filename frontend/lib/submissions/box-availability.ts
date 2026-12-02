import type { AssignmentSummary, SubmissionAssignment } from "@/types/api";

/**
 * Warum eine offene Abgabe zurzeit nicht in der öffentlichen Abgabebox steht (Backend
 * SubmissionService.box_availability, gleiche Regel wie abgabebox-backend element_resolver):
 * - «upcoming»: kein Element einreichbar, aber mindestens ein Zeitfenster beginnt später
 * - «expired»: kein Element einreichbar und keines öffnet mehr; Fenster/Stichtag abgelaufen
 * null = in der Abgabebox (oder abgeschlossen, noch nicht geladen, ohne Elemente).
 */
export type BoxHint =
  | { kind: "upcoming"; opensOn: string | null; count: number }
  | { kind: "expired"; count: number; lastWindowEnd: string | null };

export function boxHint(summary: AssignmentSummary | undefined, completed: boolean): BoxHint | null {
  const box = summary?.box;
  if (!box || completed || box.open > 0) return null;
  if (box.upcoming > 0) return { kind: "upcoming", opensOn: box.next_opens_on, count: box.upcoming };
  if (box.expired > 0) return { kind: "expired", count: box.expired, lastWindowEnd: box.last_window_end };
  return null;
}

/**
 * Reiter «Offen» aufteilen: Abgaben mit abgelaufenem Zeitfenster zählen nicht mehr als offen,
 * sondern erscheinen unten als eigene Gruppe (nicht automatisch geschlossen).
 */
export function splitOpenAssignments<T extends Pick<SubmissionAssignment, "id" | "completed_at">>(
  assignments: T[],
  summaries: Record<string, AssignmentSummary>,
): { active: T[]; expired: T[] } {
  const active: T[] = [];
  const expired: T[] = [];
  for (const assignment of assignments) {
    if (assignment.completed_at) continue;
    (boxHint(summaries[assignment.id], false)?.kind === "expired" ? expired : active).push(assignment);
  }
  return { active, expired };
}
