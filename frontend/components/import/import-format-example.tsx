"use client";

import { ReactNode, useState } from "react";
import { useTranslations } from "next-intl";

import { DataTable } from "@/components/ui/data-table";

/**
 * Aufklappbares «Beispiel anzeigen» für Tabellen-Importe (CSV/Excel), generisch für Termine,
 * Listen und weitere Importe. Spalten und Beispielzeilen kommen vom Backend aus derselben
 * Spaltendefinition wie Import und Export (Termine: `GET /api/events/import-format`,
 * `services/event_table_format.py`) - neue Felder erscheinen hier ohne Textänderung.
 *
 * Erst beim Aufklappen geladen. Format-Texte je Art unter `importFormat.kinds.<format>` (eigener Namespace, je Bereich in message-scopes.ts eintragen);
 * eine Beschreibung je Spalte liefert der Aufrufer (`describe`), leer = keine.
 */
export type ImportFormatColumn = { field: string; header: string; format: string; required: boolean };
export type ImportFormat = { columns: ImportFormatColumn[]; rows: string[][] };

type Props = {
  loadFormat: () => Promise<ImportFormat>;
  /** Kurzbeschreibung einer Spalte (z. B. aus dem Namespace des Bereichs). */
  describe?: (column: ImportFormatColumn) => string;
  /** Beispieldatei: Download-Pfade (GET) für CSV und Excel. */
  downloads?: { csv?: string; xlsx?: string };
  /** Text über der Tabelle (z. B. Hinweise zum Format). */
  intro?: ReactNode;
  /** Zusatz rechts in der Kopfzeile (z. B. «Pflicht: …» oder ein Hilfe-Popover). */
  summaryExtra?: ReactNode;
};

export function ImportFormatExample({ loadFormat, describe, downloads, intro, summaryExtra }: Props) {
  const t = useTranslations("importFormat");
  const [format, setFormat] = useState<ImportFormat | null>(null);
  const [state, setState] = useState<"idle" | "loading" | "error">("idle");

  function handleToggle(open: boolean) {
    if (!open || format || state === "loading") return;
    setState("loading");
    loadFormat()
      .then((result) => {
        setFormat(result);
        setState("idle");
      })
      .catch(() => setState("error"));
  }

  return (
    <details className="card import-help-card" onToggle={(event) => handleToggle((event.currentTarget as HTMLDetailsElement).open)}>
      <summary className="import-help-summary">
        <span>{t("show")}</span>
        {summaryExtra ? <span className="muted">{summaryExtra}</span> : null}
      </summary>
      <div className="import-help-body">
        {intro}
        {downloads?.csv || downloads?.xlsx ? (
          <div className="import-format-downloads">
            <span className="field-label">{t("download")}</span>
            {downloads.xlsx ? (
              <a className="button-secondary button-ghost" href={downloads.xlsx} download>
                {t("downloadXlsx")}
              </a>
            ) : null}
            {downloads.csv ? (
              <a className="button-secondary button-ghost" href={downloads.csv} download>
                {t("downloadCsv")}
              </a>
            ) : null}
          </div>
        ) : null}
        {state === "loading" ? <p className="muted">{t("loading")}</p> : null}
        {state === "error" ? <p className="muted">{t("loadFailed")}</p> : null}
        {format ? (
          <>
            <h3 className="field-label">{t("columnsTitle")}</h3>
            <DataTable columns={[t("colColumn"), t("colDescription"), t("colFormat"), t("colRequired")]}>
              {format.columns.map((column) => (
                <tr key={column.field}>
                  <td>
                    <code>{column.header}</code>
                  </td>
                  <td>{describe?.(column) ?? ""}</td>
                  <td>{t.has(`kinds.${column.format}`) ? t(`kinds.${column.format}`) : ""}</td>
                  <td>{column.required ? t("yes") : t("no")}</td>
                </tr>
              ))}
            </DataTable>
            <h3 className="field-label">{t("exampleTitle")}</h3>
            <DataTable columns={format.columns.map((column) => ({ key: column.field, label: column.header }))}>
              {format.rows.map((row, index) => (
                <tr key={index}>
                  {format.columns.map((column, cell) => (
                    <td key={column.field} className="import-format-cell">
                      {row[cell] ?? ""}
                    </td>
                  ))}
                </tr>
              ))}
            </DataTable>
          </>
        ) : null}
      </div>
    </details>
  );
}
