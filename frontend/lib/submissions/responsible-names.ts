import type { ParticipantSummary, SubmissionElementStatusEntry } from "@/types/api";

/** Namen der Verantwortlichen eines Abgabe-Elements (A-6): aus der Mitgliederliste, sonst aus den
 * vom Server mitgelieferten Namen (Leser ohne participants.read). `null` = Name unbekannt. */
export function responsibleNameList(
  element: Pick<SubmissionElementStatusEntry, "responsible_participant_id" | "responsible_participant_ids" | "responsible_participant_names">,
  participants: Pick<ParticipantSummary, "id" | "display_name">[],
): (string | null)[] {
  const ids = element.responsible_participant_ids?.length
    ? element.responsible_participant_ids
    : element.responsible_participant_id ? [element.responsible_participant_id] : [];
  return ids.map((id, index) =>
    participants.find((participant) => participant.id === id)?.display_name || element.responsible_participant_names?.[index] || null
  );
}
