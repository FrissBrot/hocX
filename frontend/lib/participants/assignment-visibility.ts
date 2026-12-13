"use client";

import { useEffect, useState } from "react";

import { browserApiFetch } from "@/lib/api/client";

/** Sieht eine Person, was ihr zugewiesen wird? (POST /api/participants/assignment-visibility,
 * Nutzerentscheid 1.12.2). ``missing_permission`` nur für Personen mit Rollenverwaltung. */
export type AssignmentVisibility = {
  participant_id: string;
  can_see: boolean;
  visible_after_close: boolean;
  missing_permission: string | null;
  /** Grund-Code vom Backend (gleiche Leseregel wie sonst); Gründe ausser draft_later nur mit Rollenverwaltung */
  reason?: "draft_later" | "not_in_circle" | "missing_read" | "level" | "not_assigned" | null;
  circle_name?: string | null;
};

export type AssignmentVisibilityScope =
  | { kind: "todo"; protocolId?: string | null }
  | { kind: "submission"; submissionAssignmentId?: string | null };

/** Lädt die Sichtbarkeit für die gewählten Personen (leer = nichts zu prüfen). Fehler bleiben
 * still: die Warnung ist eine Hilfe, kein Hindernis - Speichern bleibt immer erlaubt. */
export function useAssignmentVisibility(scope: AssignmentVisibilityScope, participantIds: (string | null | undefined)[], enabled = true) {
  const [result, setResult] = useState<Record<string, AssignmentVisibility>>({});
  const ids = [...new Set(participantIds.filter((id): id is string => Boolean(id)))].sort();
  const key = ids.join(",");
  const protocolId = scope.kind === "todo" ? scope.protocolId ?? null : null;
  const assignmentId = scope.kind === "submission" ? scope.submissionAssignmentId ?? null : null;
  useEffect(() => {
    if (!enabled || !key) {
      setResult({});
      return;
    }
    let cancelled = false;
    browserApiFetch<AssignmentVisibility[]>("/api/participants/assignment-visibility", {
      method: "POST",
      body: JSON.stringify({
        kind: scope.kind,
        participant_ids: key.split(","),
        ...(protocolId ? { protocol_id: protocolId } : {}),
        ...(assignmentId ? { submission_assignment_id: assignmentId } : {}),
      }),
    })
      .then((rows) => {
        if (!cancelled) setResult(Object.fromEntries((rows ?? []).map((row) => [row.participant_id, row])));
      })
      .catch(() => {
        if (!cancelled) setResult({});
      });
    return () => {
      cancelled = true;
    };
  }, [enabled, key, scope.kind, protocolId, assignmentId]);
  return result;
}
