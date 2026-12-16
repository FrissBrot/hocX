// Listen-Import aus CSV/Excel (1.15): Typen der Antworten von /api/lists/{id}/import*
// (backend/app/schemas/list_import.py). Eigene Datei statt types/api.ts, damit parallele
// Import-Arbeiten nicht an derselben Stelle ändern.

import { browserApiBaseUrl } from "@/lib/api/client";
import type { StructuredListValueType } from "@/types/api";

export type ListImportTokenStatus = "ok" | "ambiguous" | "notFound" | "notAllowed" | "invalid" | "newOption";

/** Grund einer ungültigen Zelle (1.17, L5). */
export type ListImportInvalidReason = "notNumber" | "notDate" | "notBoolean" | "unknownOption" | "optionLimit" | "tooLong" | "invalid";

export type ListImportCandidate = { id: string; label: string; inactive: boolean };

export type ListImportToken = {
  text: string;
  status: ListImportTokenStatus;
  id: string | null;
  label: string | null;
  candidates: ListImportCandidate[];
  reason?: ListImportInvalidReason | null;
};

export type ListImportCell = { column_id: string; text: string; tokens: ListImportToken[] };

export type ListImportRow = {
  index: number;
  row_number: number;
  action: "create" | "update";
  cells: ListImportCell[];
  open_count: number;
  /** Pflichtspalten ohne gültigen Wert: eine neue Zeile wird dann ausgelassen (Entscheid F8) */
  missing_required?: string[];
};

export type ListImportPreview = {
  detected_columns: string[];
  resolved_map: Record<string, string>;
  rows: ListImportRow[];
  create_count: number;
  update_count: number;
  open_count: number;
  invalid_count?: number;
  skip_count?: number;
  skipped_empty: number;
  people_allowed: boolean;
  can_create_people: boolean;
};

export type ListImportResult = { created: number; updated: number; people_created: number; open_count: number; skipped?: number; invalid?: number };

export type ListImportFormat = {
  columns: { id: string; title: string; value_type: StructuredListValueType; examples: string[] }[];
};

/** Spaltentypen, die als Schlüssel für «bestehende Einträge aktualisieren» dienen können. */
export const LIST_IMPORT_KEY_TYPES: StructuredListValueType[] = ["text", "participant", "event"];

/** Schlüssel einer Auswahl in der Vorschau: Zeile, Spalte, Wert-Nr. (wie im Backend). */
export function choiceKey(rowIndex: number, columnId: string, tokenIndex: number): string {
  return `${rowIndex}:${columnId}:${tokenIndex}`;
}

/** Wird ein nicht gefundener Wert beim Import als Person ohne Login angelegt? (nie E-Mail) */
export function willCreatePerson(valueType: StructuredListValueType, token: ListImportToken, createMissing: boolean): boolean {
  return createMissing && token.status === "notFound" && valueType !== "event" && !token.text.includes("@");
}

// ── Neue Liste aus Datei (1.16): /api/lists/from-file(/preview) ──

export type ListFromFileColumn = {
  /** Spaltenkopf der Datei */
  source: string;
  title: string;
  value_type: StructuredListValueType;
  include: boolean;
  /** Spalten-ID in der Vorschau (Zellen und Auswahl-Schlüssel) */
  key: string;
};

export type ListFromFilePreview = { columns: ListFromFileColumn[]; max_columns: number; preview: ListImportPreview };

export type ListFromFileResult = { list_id: string; created: number; people_created: number; open_count: number; invalid?: number };

/** Vorschlag für den Listennamen aus dem Dateinamen (ohne Endung, «_»/«-» als Leerzeichen). */
export function listNameFromFile(filename: string): string {
  return filename.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 200);
}

/** Fehlerzeilen herunterladen (1.17, L5): POST mit derselben Datei und denselben Angaben wie die
 * Vorschau, Antwort ist eine CSV- oder Excel-Datei (Formelschutz im Backend). Schreibt nichts. */
export async function downloadImportErrors(path: string, form: FormData, fallbackName: string): Promise<void> {
  const response = await fetch(`${browserApiBaseUrl}${path}`, { method: "POST", body: form, credentials: "include" });
  if (!response.ok) throw new Error(String(response.status));
  const match = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "");
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = match?.[1] ?? fallbackName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
