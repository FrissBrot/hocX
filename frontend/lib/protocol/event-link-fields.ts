// Felder eines verknüpften Termins («Termin verknüpfen», Blöcke im Protokoll-Editor 1.16, Teil 2).
// Eigenes Modul: nur die nachgeladenen Dialoge brauchen es (Budget der Protokollseite).

import type { EventLinkField } from "@/lib/protocol/block-kind";

/** Felder eines Termins, die ein verknüpfter Termin zeigen kann (wie EVENT_FIELDS im Baustein-Editor). */
export const EVENT_LINK_FIELDS = [
  "title", "description", "program", "event_date", "event_end_date", "start_time", "end_time", "tag", "participant_count", "organizer_ids",
  "leadership_ids", "participant_ids", "spezial1_ids", "spezial2_ids", "spezial3_ids", "location", "spezial_text1", "spezial_text2",
  "spezial_text3", "spezial_time1", "spezial_time2", "spezial_count1", "spezial_count2", "spezial_count3",
] as const;

/** Vorauswahl beim Verknüpfen (Datum, Beginn/Ende, Standort, Leitungsteam). */
export const EVENT_LINK_DEFAULT_FIELDS = ["event_date", "start_time", "end_time", "location", "leadership_ids"] as const;


/** Gespeicherte Felder in ihrer Reihenfolge, danach die übrigen (abgewählt) - zum Einstellen. */
export function eventLinkFields(saved: unknown): EventLinkField[] {
  const known = new Set<string>(EVENT_LINK_FIELDS);
  const result: EventLinkField[] = [];
  const seen = new Set<string>();
  for (const entry of Array.isArray(saved) ? saved : []) {
    const field = entry && typeof entry === "object" ? String((entry as Record<string, unknown>).field ?? "") : "";
    if (!known.has(field) || seen.has(field)) continue;
    seen.add(field);
    const record = entry as Record<string, unknown>;
    result.push({ field, label: String(record.label ?? ""), enabled: record.enabled !== false });
  }
  for (const field of EVENT_LINK_FIELDS) if (!seen.has(field)) result.push({ field, label: "", enabled: false });
  return result;
}

/** Wörter (ab 4 Zeichen) aus dem Traktandentitel, die im Termin vorkommen: «passt zum Traktandum». */
export function matchesAgendaTitle(agendaTitle: string, event: { title?: string | null; tag?: string | null }): boolean {
  const words = agendaTitle.toLowerCase().split(/[^\p{L}\p{N}]+/u).filter((word) => word.length >= 4);
  if (!words.length) return false;
  const haystack = `${event.title ?? ""} ${event.tag ?? ""}`.toLowerCase();
  return words.some((word) => haystack.includes(word));
}
