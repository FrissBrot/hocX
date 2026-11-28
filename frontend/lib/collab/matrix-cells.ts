/**
 * Matrixzellen einzeln speichern (Collaboration 1.7, Collaboration-Audit F-05).
 *
 * Vorher speicherte jede Zelle die ganze Blockkonfiguration: zwei Personen in verschiedenen Zellen
 * überschrieben sich oder bekamen einen config_conflict. Jetzt geht nur die Zelle an
 * PATCH …/matrix-cells, mit dem Wert, von dem der Editor ausging (`expected`).
 *
 * Gespeicherte Form einer Zelle: column.row_values[rowId] (älteres Schema: column.values[rowId]).
 */

type Config = Record<string, unknown>;
type Cell = Record<string, unknown>;

function asObject(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function columnsOf(config: Config | null | undefined): Array<Record<string, unknown>> {
  return Array.isArray(config?.columns) ? (config.columns as Array<Record<string, unknown>>) : [];
}

export function matrixCellKey(blockId: string, columnId: string, rowId: string): string {
  return `${blockId}|${columnId}|${rowId}`;
}

/** Gespeicherter Inhalt einer Zelle ({} wenn leer oder Spalte unbekannt). */
export function storedMatrixCell(config: Config | null | undefined, columnId: string, rowId: string): Cell {
  const column = columnsOf(config).find((item) => String(item.id ?? "") === columnId);
  if (!column) return {};
  return asObject(asObject(column.row_values ?? column.values)[rowId]);
}

/** Konfiguration mit ersetztem Zellinhalt; unverändert, wenn es die Spalte nicht (mehr) gibt. */
export function withMatrixCell<T extends Config>(config: T, columnId: string, rowId: string, value: Cell): T {
  const columns = columnsOf(config);
  if (!columns.some((item) => String(item.id ?? "") === columnId)) return config;
  return {
    ...config,
    columns: columns.map((column) => {
      if (String(column.id ?? "") !== columnId) return column;
      const { values: legacy, ...rest } = column;
      return { ...rest, row_values: { ...asObject(column.row_values ?? legacy), [rowId]: value } };
    }),
  };
}

/**
 * Serverstand eines Blocks übernehmen, aber Zellen mit eigener, noch nicht gespeicherter Eingabe
 * (`dirtyKeys`, siehe matrixCellKey) auf dem lokalen Stand lassen.
 */
export function keepDirtyMatrixCells<T extends Config>(blockId: string, server: T, local: Config | null | undefined, dirtyKeys: Iterable<string>): T {
  let result = server;
  const prefix = `${blockId}|`;
  for (const key of dirtyKeys) {
    if (!key.startsWith(prefix)) continue;
    const [columnId, rowId] = key.slice(prefix.length).split("|");
    if (columnId === undefined || rowId === undefined) continue;
    result = withMatrixCell(result, columnId, rowId, storedMatrixCell(local, columnId, rowId));
  }
  return result;
}

/** Lesbarer Inhalt für den Konfliktdialog (Text der Zelle; sonst leer). */
export function matrixCellText(cell: unknown): string {
  const text = asObject(cell).text_value;
  return typeof text === "string" ? text.replace(/\s+/g, " ").trim() : "";
}

export function sameMatrixCell(left: unknown, right: unknown): boolean {
  return canonical(asObject(left)) === canonical(asObject(right));
}

function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value && typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
    return `{${entries.map(([key, item]) => `${JSON.stringify(key)}:${canonical(item)}`).join(",")}}`;
  }
  return JSON.stringify(value ?? null);
}
