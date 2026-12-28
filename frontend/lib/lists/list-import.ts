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
  /** 1.20 (T2): Blatt, Kopfzeile und Hinweise; (T1) Quelldatei aus «Dateien» */
  reading?: TabularReading | null;
  source_file?: ListImportSourceFile | null;
};

export type ListImportResult = {
  created: number; updated: number; people_created: number; open_count: number; skipped?: number; invalid?: number;
  /** Import-Stapel (1.20, T6): «Rückgängig» 30 Tage */
  batch_id?: string | null;
};

// ── 1.20: Blatt, Kopfzeile, Hinweise, Quelle (Upload, «Dateien», Zeilen aus dem Assistenten) ──

/** Hinweis statt stillem Verlust (backend tabular_import.reading_notes). */
export type TabularNoteCode = "header_skipped" | "formulas" | "formulas_empty" | "percent" | "currency" | "merged" | "merged_vertical";

export type TabularReading = {
  sheets: { name: string; rows: number | null }[];
  sheet_index: number | null;
  header_row: number;
  suggested_header_row: number;
  notes: { code: TabularNoteCode; count: number; columns: string[] }[];
};

export type ImportedListRef = { id: string; name: string; imported_at: string; active: boolean };

export type ListImportSourceFile = { id: string; name: string; version: number | null; level: number; imported_lists: ImportedListRef[] };

/** Woher die Tabelle kommt: Upload vom Gerät, abgelegte Datei aus «Dateien» oder lokal erkannte Zeilen (Foto/Text). */
export type ListImportSource =
  | { kind: "upload"; file: File }
  | { kind: "stored"; id: string; name: string }
  | { kind: "rows"; rows: string[][]; name: string };

/** Blatt (0-basiert) und Kopfzeile (1-basiert); null = Vorschlag von hocX. */
export type ReadingChoice = { sheet: number | null; headerRow: number | null };

export const NO_READING_CHOICE: ReadingChoice = { sheet: null, headerRow: null };

export function sourceName(source: ListImportSource): string {
  return source.kind === "upload" ? source.file.name : source.name;
}

/** Quelle und Lesewahl in ein Formular der Import-Routen (genau eine Quelle, wie im Backend verlangt). */
export function appendSource(form: FormData, source: ListImportSource, choice: ReadingChoice = NO_READING_CHOICE): FormData {
  if (source.kind === "upload") form.append("file", source.file);
  else if (source.kind === "stored") form.append("stored_file_id", source.id);
  else form.append("rows", JSON.stringify(source.rows));
  if (choice.sheet !== null) form.append("sheet", String(choice.sheet));
  if (choice.headerRow !== null) form.append("header_row", String(choice.headerRow));
  return form;
}

export type ListImportBatch = {
  id: string;
  created_at: string;
  created_by_name: string | null;
  source: "file" | "text" | "assistant" | "image" | "stored_file";
  created_count: number;
  updated_count: number;
  skipped_count: number;
  status: "active" | "expired" | "undone";
  undone_at: string | null;
  undone_count: number | null;
  kept_count: number | null;
  undo_until: string;
  source_file: { id: string; name: string; version: number | null } | null;
};

export type ListImportUndoPreview = {
  status: "active" | "expired" | "undone";
  created_at: string;
  delete_count: number;
  kept_count: number;
  kept: { id: string; label: string; reason: "changed" | "linked" }[];
  updated_count: number;
};

export type ListImportUndoResult = { deleted_count: number; kept_count: number; kept: ListImportUndoPreview["kept"]; updated_count: number };

export type ImportTarget = "list" | "events" | "participants" | "finance";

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

export type ListFromFilePreview = {
  columns: ListFromFileColumn[];
  max_columns: number;
  preview: ListImportPreview;
  /** 1.20 (T3): Zielvorschlag aus den Spaltentiteln; Stufe, die die neue Liste bekommt (O9) */
  target_suggestion?: { target: ImportTarget; reason: string } | null;
  classification?: number;
};

export type ListFromFileResult = {
  list_id: string; created: number; people_created: number; open_count: number; invalid?: number; batch_id?: string | null; classification?: number;
};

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
