import type { AssignmentSummary, SubmissionAssignment, SubmissionLink } from "@/types/api";

/**
 * Warum eine offene Abgabe zurzeit nicht in der öffentlichen Abgabebox steht. Elementzustände aus
 * dem Backend (SubmissionService.box_availability, gleiche Regel wie abgabebox-backend
 * element_resolver); Links aus der Liste der Abgabe-Links (`expired` = Backend
 * submission_link_service.is_expired, wie die RLS-Policy der Abgabebox, Migration 0333).
 * Reihenfolge: kein aktiver Link → keine Elemente → öffnet später → abgelaufen → nur persönlicher Link.
 * null = in der Abgabebox (oder abgeschlossen bzw. noch nicht geladen).
 */
export type BoxHint =
  | { kind: "noLink"; reason: "unassigned" | "expired" }
  | { kind: "empty" }
  | { kind: "upcoming"; opensOn: string | null; count: number }
  | { kind: "expired"; count: number; lastWindowEnd: string | null }
  | { kind: "personalOnly"; count: number };

export type LinkState = "ok" | "unassigned" | "expired";

/** Ist die Abgabe über mindestens einen gültigen Abgabe-Link erreichbar? */
export function linkState(linkIds: string[], links: Pick<SubmissionLink, "id" | "expired">[]): LinkState {
  const assigned = links.filter((link) => linkIds.includes(link.id));
  if (assigned.length === 0) return "unassigned";
  return assigned.some((link) => !link.expired) ? "ok" : "expired";
}

/**
 * Link-Zustand einer Abgabe für die Anzeige. Wer Abgaben verwaltet, hat die Link-Liste geladen und
 * sieht Änderungen daran sofort (lokal berechnet). Alle anderen laden die Links (mit Token) nicht –
 * für sie gilt der vom Backend berechnete `link_state`; fehlt er, kein Hinweis statt eines falschen
 * «Keinem aktiven Link zugeordnet» (Fehler 1.12.1).
 */
export function assignmentLinkState(
  assignment: Pick<SubmissionAssignment, "link_ids" | "link_state">,
  links: Pick<SubmissionLink, "id" | "expired">[],
  linksLoaded: boolean,
): LinkState {
  if (linksLoaded) return linkState(assignment.link_ids, links);
  return assignment.link_state ?? "ok";
}

export function boxHint(
  summary: AssignmentSummary | undefined,
  completed: boolean,
  links: LinkState = "ok",
): BoxHint | null {
  if (completed) return null;
  if (links !== "ok") return { kind: "noLink", reason: links };
  if (!summary) return null;
  if (summary.total === 0) return { kind: "empty" };
  const box = summary.box;
  if (!box || box.open > 0) return null;
  if (box.upcoming > 0) return { kind: "upcoming", opensOn: box.next_opens_on, count: box.upcoming };
  if (box.expired > 0) return { kind: "expired", count: box.expired, lastWindowEnd: box.last_window_end };
  if ((box.personal_only ?? 0) > 0) return { kind: "personalOnly", count: box.personal_only ?? 0 };
  return null;
}

/**
 * Hinweis zur Abgabebox für eine Abgabe. «Nur intern» (1.14) steht nie in der Abgabebox - gewollt,
 * also kein Hinweis (eingereicht wird in der Pendenz).
 */
export function assignmentBoxHint(
  assignment: Pick<SubmissionAssignment, "link_ids" | "link_state" | "completed_at" | "access_mode">,
  summary: AssignmentSummary | undefined,
  links: Pick<SubmissionLink, "id" | "expired">[],
  linksLoaded: boolean,
): BoxHint | null {
  if (assignment.access_mode === "internal") return null;
  return boxHint(summary, Boolean(assignment.completed_at), assignmentLinkState(assignment, links, linksLoaded));
}

/** Kein Element einreichbar, keines öffnet später, mindestens eines ist abgelaufen. */
export function windowExpired(summary: AssignmentSummary | undefined): boolean {
  const box = summary?.box;
  if (!summary || !box || summary.total === 0) return false;
  return box.open === 0 && box.upcoming === 0 && (box.personal_only ?? 0) === 0 && box.expired > 0;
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
    (windowExpired(summaries[assignment.id]) ? expired : active).push(assignment);
  }
  return { active, expired };
}
