import type { ParticipantSummary } from "@/types/api";

/** Person nur mit Namen (1.12.2, Klasse A): Anwesenheitsliste eines Protokolls
 * (GET /api/protocols/{id}/attendance-roster) und Personen in Terminen (GET /api/events/people)
 * für Leser ohne participants.read/-manage. Ohne E-Mail, Login und Mitgliedschaftsdaten. */
export type ParticipantName = {
  id: string;
  display_name: string;
  first_name: string | null;
  last_name: string | null;
  exclude_from_attendance?: boolean;
};

/** Für Komponenten, die ParticipantSummary erwarten: fehlende Felder leer. */
export function nameOnlyParticipants(names: ParticipantName[] | null | undefined): ParticipantSummary[] {
  return (names ?? []).map((person) => ({
    id: person.id,
    tenant_id: "",
    first_name: person.first_name,
    last_name: person.last_name,
    display_name: person.display_name,
    email: null,
    is_active: true,
    joined_at: null,
    left_at: null,
    exclude_from_attendance: Boolean(person.exclude_from_attendance),
    created_at: "",
    updated_at: "",
  }));
}
