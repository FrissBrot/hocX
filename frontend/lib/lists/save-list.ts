// Listen mit Spalten speichern (Migration 0186) - gemeinsam für die Listenverwaltung am Desktop
// (components/lists/list-manager.tsx) und auf dem Handy (mobile-lists.tsx). Neue Listen gehen mit
// ihren Startspalten in einem Aufruf; bestehende Spalten über die Spalten-Endpunkte (entfernen,
// ändern, anlegen, Reihenfolge), danach Name und Rollen. Löschen und Typwechsel fragen vorher nach.
import { browserApiFetch } from "@/lib/api/client";
import { canConvert } from "@/lib/fields/can-convert";
import { isRequirable, optionsOf } from "@/lib/fields/field-values";
import type { ListColumn, ListColumnConfig, StructuredListDefinition, StructuredListValueType } from "@/types/api";

export const MAX_COLUMNS = 20;

/** Option im Formular: `id` vom Server (fehlt bei neuen), `key` nur für React. */
export type FormOption = { key: string; id?: string; label: string };

/** Spalte im Formular: `id` = Spalten-Key einer bestehenden Spalte, `localId` auch für neue.
 * Einstellungen (1.17): Zahl `decimals`/`unit`, Auswahl `options`, Pflicht `is_required`;
 * `saved*` = Stand auf dem Server. `optionMoves`: entfernte Option -> Ziel-Option oder null (leeren). */
export type ColumnFormState = {
  localId: string;
  id?: string;
  title: string;
  value_type: StructuredListValueType;
  savedType?: StructuredListValueType;
  decimals?: number | null;
  unit?: string;
  options?: FormOption[];
  is_required?: boolean;
  savedConfig?: ListColumnConfig;
  savedRequired?: boolean;
  optionMoves?: Record<string, string | null>;
  /** Umwandlung statt Leeren (1.17, L4): Vorschau des Dialogs; null = wird geladen/nicht möglich */
  conversion?: ColumnConversion | null;
};

/** Ergebnis von POST …/columns/{key}/convert/preview (schreibt nichts). */
export type ColumnConversionPreview = {
  target: StructuredListValueType;
  total: number;
  filled: number;
  convertible: number;
  failing: number;
  empty: number;
  examples: { text: string; result: string }[];
  failing_examples: string[];
  options: string[];
  too_many_options: boolean;
  locked: boolean;
};

/** Umwandlung einer Spalte im Formular: Ziel und Vorschau. Nur wenn die Vorschau zum aktuellen
 * Ziel gehört und umwandelbar ist, schickt das Speichern `convert`. */
export type ColumnConversion = { target: StructuredListValueType; preview: ColumnConversionPreview };

/** Typwechsel einer gespeicherten Spalte beim Speichern: umwandeln (mit Anzahl Unpassender) oder leeren. */
export type RetypeDetail = { title: string; convert: boolean; failing: number; filled: number };

export type ListSaveRequest = {
  name: string;
  description: string;
  is_active: boolean;
  is_group_source: boolean;
  /** Stufe beim Anlegen (1.18, P5): 1 intern, 2 vertraulich; bestehende Listen über PUT …/classification */
  classification?: number;
  columns: ColumnFormState[];
  /** localId der Spalten mit Rolle «Bezeichnung» bzw. «Verantwortliche» ("" = keine) */
  labelColumn: string;
  responsibleColumn: string;
  /** Profil aus Listen (1.17, P3): Spalten als localId ("" = keine «seit»-Spalte, [] = Verantwortliche) */
  profile?: ProfileFormState;
};

export type ProfileFormState = { show: boolean; label: string; personColumns: string[]; sinceColumn: string };

/** Profil-Felder für PATCH /api/lists/{id} (Spalten-Keys). */
function profileBody(profile: ProfileFormState | undefined, keyOf: (localId: string) => string | null | undefined) {
  if (!profile) return {};
  return {
    show_in_profile: profile.show,
    profile_label: profile.label.trim() || null,
    profile_person_columns: profile.personColumns.map((localId) => keyOf(localId)).filter((key): key is string => Boolean(key)),
    since_column_id: profile.sinceColumn ? keyOf(profile.sinceColumn) ?? null : null,
  };
}

export type ColumnUsage = { kind: string; label: string; href?: string | null };

let newColumnCounter = 0;
export function newLocalId() {
  newColumnCounter += 1;
  return `neu-${newColumnCounter}`;
}

export const isPersonType = (type: StructuredListValueType) => type === "participant" || type === "participants";

let optionCounter = 0;
export function newOptionKey() {
  optionCounter += 1;
  return `option-${optionCounter}`;
}

export function columnForForm(column: ListColumn): ColumnFormState {
  const config = column.config ?? {};
  return {
    localId: column.id,
    id: column.id,
    title: column.title,
    value_type: column.value_type,
    savedType: column.value_type,
    decimals: typeof config.decimals === "number" ? config.decimals : null,
    unit: config.unit ?? "",
    options: optionsOf(column).map((option) => ({ key: option.id, id: option.id, label: option.label })),
    is_required: Boolean(column.is_required),
    savedConfig: config,
    savedRequired: Boolean(column.is_required),
  };
}

export function columnsForForm(definition: StructuredListDefinition): ColumnFormState[] {
  return [...definition.columns].sort((left, right) => left.sort_index - right.sort_index).map(columnForForm);
}

/** Einstellungen wie die API sie annimmt: neue Optionen ohne `id` (die vergibt der Server). */
export type ColumnConfigInput = Omit<ListColumnConfig, "options"> & { options?: { id?: string; label: string }[] };

/** Einstellungen des aktuellen Typs, wie die API sie erwartet. */
export function configOf(column: ColumnFormState): ColumnConfigInput {
  if (column.value_type === "number") {
    const config: ColumnConfigInput = {};
    if (column.decimals != null) config.decimals = column.decimals;
    if (column.unit?.trim()) config.unit = column.unit.trim();
    return config;
  }
  if (column.value_type === "choice") {
    return { options: (column.options ?? []).filter((option) => option.label.trim()).map((option) => (option.id ? { id: option.id, label: option.label.trim() } : { label: option.label.trim() })) };
  }
  return {};
}

export const requiredOf = (column: ColumnFormState) => Boolean(column.is_required) && isRequirable(column.value_type);

/** Gespeicherte Optionen, die im Formular fehlen (nur Auswahl -> Auswahl). */
export function removedOptions(column: ColumnFormState) {
  if (column.savedType !== "choice" || column.value_type !== "choice") return [];
  const kept = new Set((column.options ?? []).map((option) => option.id).filter(Boolean));
  return optionsOf({ value_type: "choice", config: column.savedConfig }).filter((option) => !kept.has(option.id));
}

/** Ziel für Werte einer entfernten Option: Wahl im Formular, sonst leeren (Pflicht: erste bleibende Option). */
export function optionMoveOf(column: ColumnFormState, optionId: string): string | null {
  const chosen = column.optionMoves?.[optionId];
  if (chosen !== undefined) return chosen;
  return requiredOf(column) ? (column.options ?? []).find((option) => option.id)?.id ?? null : null;
}

/** Formular einer Spalte speicherbar? Optionen verschieden benannt; Pflicht-Auswahl braucht ein Ziel
 * für entfernte Optionen. */
export function columnSettingsValid(column: ColumnFormState, optionUsage: (optionId: string) => number = () => 0): boolean {
  if (column.value_type !== "choice") return true;
  const labels = (column.options ?? []).map((option) => option.label.trim().toLocaleLowerCase()).filter(Boolean);
  if (new Set(labels).size !== labels.length) return false;
  if (!requiredOf(column)) return true;
  return removedOptions(column).every((option) => optionUsage(option.id) === 0 || optionMoveOf(column, option.id) !== null);
}

function columnChanged(before: ListColumn, column: ColumnFormState): boolean {
  return before.title !== column.title.trim()
    || before.value_type !== column.value_type
    || JSON.stringify(configOf(column)) !== JSON.stringify(configOf(columnForForm(before)))
    || requiredOf(column) !== Boolean(before.is_required);
}

/** Wird diese Spalte beim Speichern umgewandelt (statt geleert)? Nur mit passender Vorschau. */
export function convertsOnSave(column: ColumnFormState): boolean {
  return Boolean(
    column.savedType && canConvert(column.savedType, column.value_type)
    && column.conversion?.target === column.value_type && !column.conversion.preview.locked && !column.conversion.preview.too_many_options
  );
}

function columnBody(column: ColumnFormState) {
  const body: Record<string, unknown> = { title: column.title.trim(), value_type: column.value_type, config: configOf(column), is_required: requiredOf(column) };
  // Umwandlung (Entscheid F7): passt ein Wert nicht, wird er geleert; die Person hat die Vorschau
  // mit der Anzahl gesehen und «Umwandeln und Unpassende leeren» bestätigt
  if (convertsOnSave(column)) body.convert = "clear_failing";
  // Entfernte Optionen gehen immer mit Ziel mit: unbenutzte ignoriert der Server, benutzte werden
  // geleert oder umgehängt (Entscheid F6), nie still verworfen
  const removed = removedOptions(column);
  if (removed.length) body.option_moves = Object.fromEntries(removed.map((option) => [option.id, optionMoveOf(column, option.id)]));
  return body;
}

const ordered = (columns: ListColumn[]) => [...columns].sort((left, right) => left.sort_index - right.sort_index);

export async function createListDefinition(request: ListSaveRequest): Promise<StructuredListDefinition> {
  const created = await browserApiFetch<StructuredListDefinition>("/api/lists", {
    method: "POST",
    body: JSON.stringify({
      name: request.name.trim(),
      description: request.description || null,
      is_active: request.is_active,
      is_group_source: request.is_group_source,
      classification: request.classification ?? 1,
      columns: request.columns.map((column) => ({ title: column.title.trim(), value_type: column.value_type, config: configOf(column), is_required: requiredOf(column) })),
    }),
  });
  // Rollen auf die neuen Spalten-Keys (gleiche Reihenfolge wie im Formular)
  const keyOf = (localId: string) => {
    const index = request.columns.findIndex((column) => column.localId === localId);
    return index >= 0 ? ordered(created.columns)[index]?.id ?? null : null;
  };
  return browserApiFetch<StructuredListDefinition>(`/api/lists/${created.id}`, {
    method: "PATCH",
    body: JSON.stringify({ label_column_id: keyOf(request.labelColumn), responsible_column_id: keyOf(request.responsibleColumn), ...profileBody(request.profile, keyOf) }),
  });
}

export async function updateListDefinition(
  original: StructuredListDefinition,
  request: ListSaveRequest,
  confirmations: {
    confirmRemove: (column: ListColumn, usages: ColumnUsage[]) => Promise<boolean>;
    confirmRetype: (titles: string[], details: RetypeDetail[]) => Promise<boolean>;
  }
): Promise<StructuredListDefinition | null> {
  const listId = original.id;
  const columnUrl = (key: string) => `/api/lists/${listId}/columns/${encodeURIComponent(key)}`;
  const removed = original.columns.filter((column) => !request.columns.some((entry) => entry.id === column.id));
  for (const column of removed) {
    const usages = await browserApiFetch<ColumnUsage[]>(`${columnUrl(column.id)}/usages`);
    if (!(await confirmations.confirmRemove(column, usages))) return null;
  }
  const retyped = request.columns.filter((column) => column.id && column.savedType && column.savedType !== column.value_type);
  const details = retyped.map((column) => {
    const preview = convertsOnSave(column) ? column.conversion?.preview : undefined;
    return { title: column.title, convert: Boolean(preview), failing: preview?.failing ?? 0, filled: preview?.filled ?? 0 };
  });
  if (retyped.length && !(await confirmations.confirmRetype(retyped.map((column) => column.title), details))) return null;

  let current = original;
  for (const column of removed) {
    current = await browserApiFetch<StructuredListDefinition>(columnUrl(column.id), { method: "DELETE" });
  }
  const keyByLocal: Record<string, string> = {};
  for (const column of request.columns) {
    if (column.id) {
      keyByLocal[column.localId] = column.id;
      const before = original.columns.find((entry) => entry.id === column.id);
      if (before && columnChanged(before, column)) {
        current = await browserApiFetch<StructuredListDefinition>(columnUrl(column.id), {
          method: "PATCH",
          body: JSON.stringify(columnBody(column)),
        });
      }
    } else {
      const known = new Set(current.columns.map((entry) => entry.id));
      current = await browserApiFetch<StructuredListDefinition>(`/api/lists/${listId}/columns`, {
        method: "POST",
        body: JSON.stringify({ title: column.title.trim(), value_type: column.value_type, config: configOf(column), is_required: requiredOf(column) }),
      });
      const added = current.columns.find((entry) => !known.has(entry.id));
      if (added) keyByLocal[column.localId] = added.id;
    }
  }
  const order = request.columns.map((column) => keyByLocal[column.localId]).filter(Boolean);
  if (order.join("|") !== ordered(current.columns).map((column) => column.id).join("|")) {
    current = await browserApiFetch<StructuredListDefinition>(`/api/lists/${listId}/columns/order`, {
      method: "PUT",
      body: JSON.stringify({ column_ids: order }),
    });
  }
  return browserApiFetch<StructuredListDefinition>(`/api/lists/${listId}`, {
    method: "PATCH",
    body: JSON.stringify({
      name: request.name.trim(),
      description: request.description || null,
      is_active: request.is_active,
      is_group_source: request.is_group_source,
      label_column_id: keyByLocal[request.labelColumn] ?? null,
      responsible_column_id: keyByLocal[request.responsibleColumn] ?? null,
      ...profileBody(request.profile, (localId) => keyByLocal[localId]),
    }),
  });
}
