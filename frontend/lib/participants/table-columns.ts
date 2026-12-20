import type { TableColumnInfo } from "@/types/api";

type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

/** Spaltenbeschriftung: Listennamen kommen vom Server, feste Spalten aus den Übersetzungen
 * (participants.table.columns.<key>). */
export function columnLabel(column: TableColumnInfo, t: TFunc): string {
  if (column.type === "list") return column.label ?? column.key;
  return t(`table.columns.${column.key}`);
}

/** Filterart je Spaltentyp (Spez «Filter je Spaltentyp»): Listen hat/ohne Eintrag, Datum von–bis,
 * Text enthält. Rollen/Tarif sind nicht frei filterbar (über die bestehenden Filter der Liste). */
export function filterKindFor(column: TableColumnInfo): "list" | "date" | "text" | null {
  if (column.type === "list") return "list";
  if (column.type === "date") return "date";
  if (column.type === "age") return null;
  if (column.type === "text") return "text";
  return null;
}

/** Spalten, die die bestehende Liste schon zeigt (Name, Login, Rollen, Tarif) - sie werden nicht
 * als Zusatzspalte doppelt gerendert. */
export const CORE_COLUMN_KEYS = new Set(["roles", "tariff"]);
