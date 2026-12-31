import { displayText } from "@/lib/fields/field-values";
import type { ListColumn, WholeListSnapshot } from "@/types/api";

// «Daten aktualisieren · Änderungen prüfen» (Design 1.19): Unterschied zwischen dem eingefrorenen
// Stand im Block und dem neuen Stand der Liste (Vorschau-Endpunkt). Einträge über ihre id
// abgeglichen, verglichen wird der angezeigte Text je Spalte (Personen über ihren Namen).

export type ListDiffChange = "changed" | "added" | "removed";

export type ListDiffRow = {
  id: string;
  change: ListDiffChange;
  label: string;
  before: Record<string, string>;
  after: Record<string, string>;
};

export type ListDiff = {
  rows: ListDiffRow[];
  labelColumn: ListColumn | null;
  /** Spalten mit «bisher»/«neu» (geänderte Spalten, sonst die Personen- bzw. erste Spalte) */
  columns: ListColumn[];
  unchanged: number;
};

type Entry = WholeListSnapshot["entries"][number];
type Words = { yes: string; no?: string };

/** Höchstens so viele Spaltenpaare zeigt der Dialog (Breite) */
const MAX_COLUMNS = 2;

export function listCellText(column: ListColumn, value: Record<string, unknown> | undefined, names: Record<string, string>, words: Words): string {
  const v = value ?? {};
  switch (column.value_type) {
    case "participant": {
      if (typeof v.participant_name === "string" && v.participant_name) return v.participant_name;
      const id = v.participant_id == null ? "" : String(v.participant_id);
      return id ? names[id] ?? "" : "";
    }
    case "participants": {
      const ids = Array.isArray(v.participant_ids) ? (v.participant_ids as unknown[]).map(String) : [];
      const frozen = Array.isArray(v.participant_names) ? (v.participant_names as unknown[]).filter(Boolean).map(String) : [];
      if (frozen.length) return frozen.join(", ");
      return ids.map((id) => names[id]).filter(Boolean).join(", ");
    }
    case "event":
      return typeof v.event_title === "string" ? v.event_title : "";
    default:
      return displayText(column, v, words);
  }
}

export function diffWholeListSnapshot(
  current: WholeListSnapshot | undefined,
  next: WholeListSnapshot,
  names: Record<string, string>,
  words: Words,
): ListDiff {
  const columns = next.columns ?? [];
  const labelColumn = columns.find((column) => column.id === next.label_column_id) ?? columns[0] ?? null;
  const otherColumns = columns.filter((column) => column.id !== labelColumn?.id);
  const text = (entry: Entry | undefined, column: ListColumn) => (entry ? listCellText(column, entry.values?.[column.id], names, words) : "");
  const before = new Map((current?.entries ?? []).map((entry) => [String(entry.id), entry]));
  const after = new Map((next.entries ?? []).map((entry) => [String(entry.id), entry]));
  const changedColumns = new Set<string>();
  const rows: ListDiffRow[] = [];
  let unchanged = 0;

  const row = (id: string, change: ListDiffChange, old: Entry | undefined, now: Entry | undefined): ListDiffRow => ({
    id,
    change,
    label: (labelColumn && (text(now, labelColumn) || text(old, labelColumn))) || "—",
    before: Object.fromEntries(otherColumns.map((column) => [column.id, text(old, column)])),
    after: Object.fromEntries(otherColumns.map((column) => [column.id, text(now, column)])),
  });

  for (const [id, now] of after) {
    const old = before.get(id);
    if (!old) {
      rows.push(row(id, "added", undefined, now));
      continue;
    }
    const differing = columns.filter((column) => text(old, column) !== text(now, column));
    if (!differing.length) {
      unchanged += 1;
      continue;
    }
    differing.forEach((column) => changedColumns.add(column.id));
    rows.push(row(id, "changed", old, now));
  }
  for (const [id, old] of before) {
    if (!after.has(id)) rows.push(row(id, "removed", old, undefined));
  }

  let shown = otherColumns.filter((column) => changedColumns.has(column.id));
  if (!shown.length) {
    const responsible = otherColumns.find((column) => column.id === next.responsible_column_id);
    shown = responsible ? [responsible] : otherColumns.slice(0, 1);
  }
  return { rows, labelColumn, columns: shown.slice(0, MAX_COLUMNS), unchanged };
}
