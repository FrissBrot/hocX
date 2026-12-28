import { backendFetchWithSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";
import type { ParticipantSummary, SessionInfo } from "@/types/api";

import type { ProjectPersonRef, ProjectTypeRead } from "@/components/projects/types";

/** Projektarten und Personen für Filter und Dialog (Personen nur mit «Personen ansehen»). */
export async function loadProjectBasics(session: SessionInfo): Promise<{ types: ProjectTypeRead[]; people: ProjectPersonRef[] }> {
  const [types, participants] = await Promise.all([
    backendFetchWithSession<ProjectTypeRead[]>("/api/project-types?include_archived=true").catch(() => null),
    can(session, "participants.read")
      ? backendFetchWithSession<ParticipantSummary[]>("/api/participants?active_only=true&limit=2000").catch(() => null)
      : Promise.resolve(null),
  ]);
  const people = (participants ?? [])
    .filter((person) => person.is_active && !person.left_at)
    .map((person) => ({ id: person.id, display_name: person.display_name }))
    .sort((a, b) => a.display_name.localeCompare(b.display_name));
  return { types: types ?? [], people };
}
