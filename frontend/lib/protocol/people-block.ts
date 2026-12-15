// Block «Personen anzeigen» (hocX 1.17, P4): gemeinsame Konstanten und Auswertung der Momentaufnahme.
// Backend: backend/app/services/people_block_service.py (Spalten-Keys, people_meta).

import type { WholeListSnapshot } from "@/types/api";

export const PEOPLE_CONTACT_COLUMNS = ["address", "phone", "birthdate"] as const;
export const PEOPLE_NAME_KEY = "name";

export type PeopleMeta = {
  as_of?: string;
  known_from?: string | null;
  hidden_columns?: string[];
  group_column?: string | null;
  display?: string;
  truncated?: boolean;
};

export type PeopleSnapshot = WholeListSnapshot & { people_meta?: PeopleMeta };

/** Spalten-Key einer Profil-Liste (wie LIST_PREFIX im Backend). */
export function peopleListColumn(listId: string): string {
  return `list:${listId}`;
}

function textOf(values: Record<string, unknown> | undefined, key: string): string {
  const value = values?.[key];
  return value && typeof value === "object" && "text_value" in value ? String((value as { text_value?: unknown }).text_value ?? "").trim() : "";
}

/** Namensliste: je Gruppe die Namen (ohne Gruppierung eine Zeile mit leerem Titel). */
export function peopleNameGroups(snapshot: PeopleSnapshot): { group: string; names: string[] }[] {
  const groupKey = snapshot.people_meta?.group_column ?? null;
  const groups = new Map<string, string[]>();
  for (const entry of snapshot.entries ?? []) {
    const values = entry.values as Record<string, unknown> | undefined;
    const group = groupKey ? textOf(values, groupKey) : "";
    const list = groups.get(group) ?? [];
    const name = textOf(values, PEOPLE_NAME_KEY);
    if (name) list.push(name);
    groups.set(group, list);
  }
  return [...groups.entries()].map(([group, names]) => ({ group, names }));
}
