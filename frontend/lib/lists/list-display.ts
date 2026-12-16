// Darstellung eines Tabellenblocks mit verknüpfter Liste (hocX 1.13), gleiche Regel wie im Backend
// (backend/app/services/list_display.py): «Zuordnung» nur mit Personen-Spalte, ohne gespeicherten
// Wert automatisch. Die Rollen «Bezeichnung»/«Verantwortliche» kommen immer von der Liste.
import type { ListColumn, StructuredListValueType } from "@/types/api";

export type ListDisplay = "table" | "assignment";

type ColumnLike = Pick<ListColumn, "id" | "value_type"> & { sort_index?: number };

export const isPersonValueType = (type: StructuredListValueType) => type === "participant" || type === "participants";
const isLabelValueType = (type: StructuredListValueType) => type === "text" || type === "event";

function ordered<T extends ColumnLike>(columns: T[]): T[] {
  return [...columns].sort((left, right) => (left.sort_index ?? 0) - (right.sort_index ?? 0));
}

export function hasPersonColumn(columns: ColumnLike[]): boolean {
  return columns.some((column) => isPersonValueType(column.value_type));
}

/** Tatsächliche Darstellung aus dem gespeicherten Wert (`linked_list_display`) und den Spalten der
 * angezeigten Liste (live oder Snapshot). Unbekannte Werte gelten als «automatisch». */
export function resolveListDisplay(stored: unknown, columns: ColumnLike[]): ListDisplay {
  if (!hasPersonColumn(columns)) return "table";
  return stored === "table" ? "table" : "assignment";
}

/** Spalte «Verantwortliche»: Rolle der Liste, sonst die erste Personen-Spalte («Automatisch»). */
export function responsibleColumnOf<T extends ColumnLike>(columns: T[], roleId: string | null | undefined): T | null {
  const role = columns.find((column) => column.id === roleId);
  if (role && isPersonValueType(role.value_type)) return role;
  return ordered(columns).find((column) => isPersonValueType(column.value_type)) ?? null;
}

/** Spalte «Bezeichnung»: Rolle der Liste, sonst die erste Text-/Termin-Spalte, sonst die erste. */
export function labelColumnOf<T extends ColumnLike>(columns: T[], roleId: string | null | undefined, exceptId?: string | null): T | null {
  const candidates = ordered(columns).filter((column) => column.id !== exceptId);
  const role = candidates.find((column) => column.id === roleId);
  if (role) return role;
  return candidates.find((column) => isLabelValueType(column.value_type)) ?? candidates[0] ?? null;
}

/** Filter eines Listen-Blocks (Vorlage/Protokoll): Text enthält (Text, Zahl, Datum, Personen,
 * Termin - auf dem angezeigten Wert), Auswahl über die ID der Option, Ja/Nein über den Wert
 * (1.17, L3; gleiche Regel wie documents/providers/lists.py::list_table). */
export type ListRowFilter = { column: string; text?: string; optionId?: string; bool?: boolean };

export function listRowFilter(config: Record<string, unknown>): ListRowFilter | null {
  const column = config.linked_list_filter_column;
  if (typeof column !== "string" || !column) return null;
  const optionId = typeof config.linked_list_filter_option_id === "string" && config.linked_list_filter_option_id ? config.linked_list_filter_option_id : undefined;
  const bool = typeof config.linked_list_filter_bool === "boolean" ? config.linked_list_filter_bool : undefined;
  const text = typeof config.linked_list_filter_text === "string" && config.linked_list_filter_text.trim() ? config.linked_list_filter_text : undefined;
  return optionId || bool !== undefined || text ? { column, text, optionId, bool } : null;
}

/** Passt ein Wert zum Filter? `type` ist der Typ der Filterspalte, `text` der angezeigte Wert. */
export function matchesRowFilter(filter: ListRowFilter, type: StructuredListValueType, value: Record<string, unknown> | undefined, text: () => string): boolean {
  if (type === "choice" && filter.optionId) return value?.option_id === filter.optionId;
  if (type === "boolean" && filter.bool !== undefined) return (value?.bool_value === true) === filter.bool;
  const needle = filter.text?.trim().toLowerCase();
  return !needle || text().toLowerCase().includes(needle);
}
