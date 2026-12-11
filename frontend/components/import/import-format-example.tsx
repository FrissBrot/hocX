"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { DataTable } from "@/components/ui/data-table";
import { LoadState } from "@/components/ui/load-state";

/**
 * «Beispiel anzeigen» im Import-Dialog (gemeinsam für alle Tabellen-Importe, 1.15): aufklappbarer
 * Bereich mit dem aktuellen Importformat - je Spalte Name, Feldtyp, erlaubte Werte bzw. Format und
 * Pflicht - plus 1–2 Beispielzeilen und «Beispieldatei herunterladen» als CSV und Excel.
 *
 * Der Aufrufer erzeugt Spalten und Beispielzeilen aus seiner Spaltendefinition (immer aktuell, kein
 * fest geschriebener Text); Beispielwerte möglichst aus bestehenden Daten, sonst neutrale Platzhalter.
 * Tastatur: `<details>`/`<summary>` (Enter/Leertaste) und echte Buttons.
 */
export type ImportFormatColumn = {
  name: string;
  type: string;
  format: string;
  required: boolean;
};

export type ImportTemplateFormat = "csv" | "xlsx";

type Props = {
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

export function ImportFormatExample({ columns, exampleRows, onDownload, loading = false, failed = false, onRetry, onOpen }: Props) {
  const t = useTranslations("common.importExample");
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
      <summary>{t("show")}</summary>
      {loading || failed ? (
        <LoadState failed={failed} onRetry={onRetry ?? (() => undefined)} />
      ) : (
        <div className="import-example-body">
          <DataTable columns={[t("column"), t("type"), t("format"), t("required")]} emptyMessage={t("noColumns")}>
            {columns.map((column) => (
              <tr key={column.name}>
                <td>{column.name}</td>
                <td>{column.type}</td>
                <td>{column.format}</td>
                <td>{column.required ? t("yes") : t("no")}</td>
              </tr>
            ))}
          </DataTable>
          <span className="field-label">{t("exampleRows")}</span>
          <DataTable columns={columns.map((column) => column.name)} emptyMessage={t("noColumns")}>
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
                {t("downloadXlsx")}
              </button>
              <button type="button" className="button-secondary" disabled={downloading !== null} onClick={() => void download("csv")}>
                {t("downloadCsv")}
              </button>
            </div>
          ) : null}
        </div>
      )}
    </details>
  );
}
