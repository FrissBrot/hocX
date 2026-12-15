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

function snapshotHasContacts(snapshot: unknown): boolean {
  if (!snapshot || typeof snapshot !== "object") return false;
  const columns = (snapshot as { columns?: unknown }).columns;
  return Array.isArray(columns) && columns.some((column) => !!column && typeof column === "object" && (PEOPLE_CONTACT_COLUMNS as readonly unknown[]).includes((column as { id?: unknown }).id));
}

/** Personen-Block mit Kontaktspalten (Einstellung, Momentaufnahme oder «Rückgängig»): das Protokoll ist
 *  sofort «vertraulich» (1.17). Wie people_block_service.has_contacts im Backend. */
export function peopleBlockHasContacts(config: Record<string, unknown> | null | undefined): boolean {
  if (!config || config.people_block !== true) return false;
  const columns = config.people_columns;
  if (Array.isArray(columns) && columns.some((key) => (PEOPLE_CONTACT_COLUMNS as readonly unknown[]).includes(key))) return true;
  const snapshot = config.list_snapshot;
  return snapshotHasContacts(snapshot) || (!!snapshot && typeof snapshot === "object" && snapshotHasContacts((snapshot as { previous?: unknown }).previous));
}
