"use client";

import { useState } from "react";

import { DataTable } from "@/components/ui/data-table";
import { LoadState } from "@/components/ui/load-state";

/**
 * «Beispiel anzeigen» im Import-Dialog (gemeinsam für alle Tabellen-Importe, 1.15): aufklappbarer
 * Bereich mit dem aktuellen Importformat - je Spalte Name, Feldtyp, erlaubte Werte bzw. Format und
 * Pflicht - plus 1–2 Beispielzeilen und «Beispieldatei herunterladen» als CSV und Excel.
 *
 * Der Aufrufer erzeugt Spalten und Beispielzeilen aus seiner Spaltendefinition (immer aktuell, kein
 * fest geschriebener Text); Beispielwerte möglichst aus bestehenden Daten, sonst neutrale Platzhalter.
 * Texte gibt der Aufrufer aus seinem Bereichs-Namespace (`labels`), damit sie nicht im überall
 * geladenen `common`-Namespace liegen (Bundle-Budget).
 * Tastatur: `<details>`/`<summary>` (Enter/Leertaste) und echte Buttons.
 */
export type ImportFormatExampleLabels = {
  show: string;
  column: string;
  type: string;
  format: string;
  required: string;
  yes: string;
  no: string;
  exampleRows: string;
  noColumns: string;
  downloadXlsx: string;
  downloadCsv: string;
};

export type ImportFormatColumn = {
  name: string;
  type: string;
  format: string;
  required: boolean;
};

export type ImportTemplateFormat = "csv" | "xlsx";

type Props = {
  labels: ImportFormatExampleLabels;
  columns: ImportFormatColumn[];
  exampleRows: string[][];
  /** Beispieldatei herunterladen; ohne Angabe keine Download-Knöpfe. */
  onDownload?: (format: ImportTemplateFormat) => Promise<void>;
  loading?: boolean;
  failed?: boolean;
  onRetry?: () => void;
  /** Wird beim ersten Aufklappen aufgerufen (Format erst bei Bedarf laden). */
  onOpen?: () => void;
};

export function ImportFormatExample({ labels, columns, exampleRows, onDownload, loading = false, failed = false, onRetry, onOpen }: Props) {
  const [downloading, setDownloading] = useState<ImportTemplateFormat | null>(null);

  async function download(format: ImportTemplateFormat) {
    if (!onDownload) return;
    setDownloading(format);
    try {
      await onDownload(format);
    } finally {
      setDownloading(null);
    }
  }

  return (
    <details className="card import-example" onToggle={(event) => (event.currentTarget.open ? onOpen?.() : undefined)}>
      <summary>{labels.show}</summary>
      {loading || failed ? (
        <LoadState failed={failed} onRetry={onRetry ?? (() => undefined)} />
      ) : (
        <div className="import-example-body">
          <DataTable columns={[labels.column, labels.type, labels.format, labels.required]} emptyMessage={labels.noColumns}>
            {columns.map((column) => (
              <tr key={column.name}>
                <td>{column.name}</td>
                <td>{column.type}</td>
                <td>{column.format}</td>
                <td>{column.required ? labels.yes : labels.no}</td>
              </tr>
            ))}
          </DataTable>
          <span className="field-label">{labels.exampleRows}</span>
          <DataTable columns={columns.map((column) => column.name)} emptyMessage={labels.noColumns}>
            {exampleRows.map((row, rowIndex) => (
              <tr key={rowIndex}>
                {columns.map((column, columnIndex) => (
                  <td key={column.name}>{row[columnIndex] ?? ""}</td>
                ))}
              </tr>
            ))}
          </DataTable>
          {onDownload ? (
            <div className="import-example-actions">
              <button type="button" className="button-secondary" disabled={downloading !== null} onClick={() => void download("xlsx")}>
                {labels.downloadXlsx}
              </button>
              <button type="button" className="button-secondary" disabled={downloading !== null} onClick={() => void download("csv")}>
                {labels.downloadCsv}
              </button>
            </div>
          ) : null}
        </div>
      )}
    </details>
  );
}
