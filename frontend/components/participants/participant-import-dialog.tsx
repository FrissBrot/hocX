"use client";

import { useMemo } from "react";
import { useTranslations } from "next-intl";

import { ColumnMap, ColumnMappingModal, MappingTarget } from "@/components/import/column-mapping-modal";
import { Badge } from "@/components/ui/badge";
import { HelpPopover } from "@/components/ui/help-popover";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { CSV_TEMPLATE } from "@/lib/utils/participant-csv";
import { formatDate } from "@/lib/utils/format";
import type { ParticipantImportPreview, ParticipantSummary } from "@/types/api";

/**
 * Mitglieder aus CSV/Excel importieren (Spaltenzuordnung, Vorschau, Import). Gemeinsam für die
 * Mitgliederseite und den Einrichtungs-Assistenten (Schritt «members»).
 */
export type ParticipantImportResult = { imported: ParticipantSummary[]; duplicates: string[]; errors: string[]; skipped?: string[] };

type ImportField = "first_name" | "last_name" | "nickname" | "company_name" | "email" | "joined_at";
type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

function importTargets(t: TFunc): MappingTarget<ImportField>[] {
  return [
    { field: "first_name", label: t("columns.firstName") },
    { field: "last_name", label: t("columns.lastName") },
    { field: "nickname", label: t("importModal.fields.nickname") },
    { field: "company_name", label: t("importModal.fields.companyName") },
    { field: "email", label: t("columns.email") },
    { field: "joined_at", label: t("importModal.fields.joinedAt") },
  ];
}

const IMPORT_STATUS_BADGE: Record<ParticipantImportPreview["rows"][number]["status"], "success" | "warning" | "neutral" | "danger"> = {
  new: "success",
  duplicate: "warning",
  skipped: "neutral",
  error: "danger",
};

function downloadCsvTemplate() {
  const url = URL.createObjectURL(new Blob([CSV_TEMPLATE], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "hocx-mitglieder-vorlage.csv"; // i18n-ok: Dateiname
  link.click();
  URL.revokeObjectURL(url);
}

function importBody(file: File, columnMap: ColumnMap<ImportField> | null): FormData {
  const body = new FormData();
  body.append("file", file);
  if (columnMap) body.append("column_map", JSON.stringify(columnMap));
  return body;
}

export function ParticipantImportDialog({
  open,
  onClose,
  onImported,
  onError,
}: {
  open: boolean;
  onClose: () => void;
  onImported: (result: ParticipantImportResult) => void | Promise<void>;
  /** Eigene Fehlerbehandlung (z. B. AVV fehlt im Assistenten); true = behandelt, kein Toast */
  onError?: (error: unknown) => boolean;
}) {
  const t = useTranslations("participants");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const importFields = useMemo(() => importTargets(t), [t]);

  async function loadImportPreview(file: File, columnMap: ColumnMap<ImportField> | null) {
    return browserApiFetch<ParticipantImportPreview>("/api/participants/import/preview", {
      method: "POST",
      body: importBody(file, columnMap),
      timeoutMs: LONG_RUNNING_TIMEOUT_MS,
    });
  }

  async function runImport(file: File, columnMap: ColumnMap<ImportField>) {
    try {
      const result = await browserApiFetch<ParticipantImportResult>("/api/participants/import", {
        method: "POST",
        body: importBody(file, columnMap),
        timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      await onImported(result);
    } catch (error) {
      // Dialog bleibt offen (audit F9, 2026-08-16): ein kurzer Fehler soll nicht zur erneuten
      // Dateiauswahl zwingen.
      if (!onError?.(error)) showToast(apiErrorMessage(error, tCommon, "csvImportErrors", t("toasts.csvImportFailed")), "error");
      throw error;
    }
  }

  function importRowStatus(row: ParticipantImportPreview["rows"][number]): string {
    if (row.status === "error" || row.status === "skipped") {
      const key = `importModal.rowErrors.${row.error_code ?? "unknown"}`;
      return t.has(key) ? t(key) : t("importModal.rowErrors.unknown");
    }
    return row.status === "new" ? t("importModal.status.new") : t("importModal.status.duplicate");
  }

  /** CSV der abgewiesenen Zeilen (Fehler, übersprungen, Dublette) mit Grund – nur aus den Daten, die
   * die Vorschau ohnehin schon zeigt (kein neuer Serverweg, keine zusätzliche Datenpreisgabe). */
  function downloadRejectedRows(preview: ParticipantImportPreview) {
    const rejected = preview.rows.filter((row) => row.status !== "new");
    if (!rejected.length) return;
    const cell = (value: string | null | undefined) => `"${String(value ?? "").replace(/"/g, '""')}"`;
    const header = [t("importModal.columns.row"), t("csvPreview.displayName"), t("columns.email"), t("importModal.errorCsv.reason")];
    const lines = [header.map(cell).join(";")];
    for (const row of rejected) {
      lines.push([cell(String(row.row_number)), cell(row.display_name), cell(row.email), cell(importRowStatus(row))].join(";"));
    }
    const blob = new Blob(["﻿" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "hocx-import-fehlerzeilen.csv"; // i18n-ok: Dateiname
    link.click();
    URL.revokeObjectURL(url);
  }

  return (
    <ColumnMappingModal<ImportField, ParticipantImportPreview>
      open={open}
      onClose={onClose}
      title={t("importModal.title")}
      description={t("importModal.description")}
      targets={importFields}
      loadPreview={loadImportPreview}
      onImport={runImport}
      errorMessage={(error) => apiErrorMessage(error, tCommon, "csvImportErrors", t("toasts.csvImportFailed"))}
      help={
        <p className="field-help">
          {t("importModal.help")}{" "}
          <HelpPopover topic={t("importModal.title")} docs={{ page: "mitglieder", anchor: "import" }}>{t("csvPreview.help")}</HelpPopover>
        </p>
      }
      secondaryAction={
        <button type="button" className="button-secondary" onClick={downloadCsvTemplate}>{t("csvPreview.template")}</button>
      }
      previewColumns={[
        t("importModal.columns.row"),
        t("csvPreview.displayName"),
        t("columns.firstName"),
        t("columns.lastName"),
        t("columns.email"),
        t("importModal.fields.joinedAt"),
        t("columns.status"),
      ]}
      renderSummary={(preview) => (
        <>
          <Badge variant="success">{t("importModal.summary.new", { count: preview.new_count })}</Badge>
          {preview.duplicate_count > 0 ? <Badge variant="warning">{t("importModal.summary.duplicates", { count: preview.duplicate_count })}</Badge> : null}
          {preview.skipped_count > 0 ? <Badge variant="neutral">{t("importModal.summary.skipped", { count: preview.skipped_count })}</Badge> : null}
          {preview.error_count > 0 ? <Badge variant="danger">{t("importModal.summary.errors", { count: preview.error_count })}</Badge> : null}
          {preview.error_count + preview.skipped_count + preview.duplicate_count > 0 ? (
            <button type="button" className="button-ghost csv-import-error-download" onClick={() => downloadRejectedRows(preview)}>
              {t("importModal.errorCsv.download")}
            </button>
          ) : null}
        </>
      )}
      renderRows={(preview) =>
        preview.rows.map((row) => (
          <tr key={row.row_number} className={row.status === "error" ? "table-row-error" : undefined}>
            <td>{row.row_number}</td>
            <td><strong>{row.display_name || "—"}</strong></td>
            <td>{row.first_name ?? <span className="muted">—</span>}</td>
            <td>{row.last_name ?? <span className="muted">—</span>}</td>
            <td>{row.email ?? <span className="muted">—</span>}</td>
            <td>{row.joined_at ? formatDate(row.joined_at) : <span className="muted">—</span>}</td>
            <td><Badge variant={IMPORT_STATUS_BADGE[row.status]}>{importRowStatus(row)}</Badge></td>
          </tr>
        ))
      }
      canImport={(preview) => preview.new_count > 0}
      importLabel={(preview) => t("csvPreview.importEntries", { count: preview.new_count })}
    />
  );
}
