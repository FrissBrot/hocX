"use client";

import { useMemo } from "react";
import { useTranslations } from "next-intl";

import { ColumnMap, ColumnMappingModal } from "@/components/import/column-mapping-modal";
import { Badge } from "@/components/ui/badge";
import { HelpPopover } from "@/components/ui/help-popover";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatDate } from "@/lib/utils/format";
import type { EventImportPreview, EventSummary } from "@/types/api";

/**
 * Termin-Import aus CSV oder XLSX mit Spaltenzuordnung (gemeinsamer ColumnMappingModal), genutzt
 * von der Terminseite (event-manager.tsx) und vom Einrichtungs-Assistenten (Schritt «Termine»).
 */
export type EventCsvTargetField = "event_date" | "event_end_date" | "tag" | "title" | "description" | "participant_count";
type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

export function eventCsvTargetFields(t: TFunc): { field: EventCsvTargetField; label: string; required?: boolean }[] {
  return [
    { field: "event_date", label: t("form.startDate"), required: true },
    { field: "event_end_date", label: t("form.endDate") },
    { field: "tag", label: t("form.tag") },
    { field: "title", label: t("form.title"), required: true },
    { field: "description", label: t("columns.description") },
    { field: "participant_count", label: t("columns.participantCount") },
  ];
}

function importBody(file: File, columnMap: ColumnMap<EventCsvTargetField> | null): FormData {
  const body = new FormData();
  body.append("file", file);
  if (columnMap) body.append("column_map", JSON.stringify(columnMap));
  return body;
}

export function EventImportDialog({
  open,
  onClose,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  onImported: (events: EventSummary[]) => void;
}) {
  const t = useTranslations("events");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const targets = useMemo(() => eventCsvTargetFields(t), [t]);

  // Übersetzbarer Zeilenfehler aus der Vorschau (error_code + Parameter), sonst Backend-Text.
  function csvRowError(row: EventImportPreview["rows"][number]): string {
    if (row.error_code && t.has(`csvErrors.${row.error_code}`)) {
      return t(`csvErrors.${row.error_code}`, (row.error_params ?? {}) as Record<string, string | number>);
    }
    return row.error ?? "";
  }

  async function loadImportPreview(file: File, columnMap: ColumnMap<EventCsvTargetField> | null) {
    return browserApiFetch<EventImportPreview>("/api/events/import-csv/preview", { method: "POST", body: importBody(file, columnMap) });
  }

  async function runImport(file: File, columnMap: ColumnMap<EventCsvTargetField>) {
    try {
      const imported = await browserApiFetch<EventSummary[]>("/api/events/import-csv", {
        method: "POST",
        body: importBody(file, columnMap),
        timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      showToast(t("toasts.importedCount", { count: imported.length }), "success");
      onImported(imported);
    } catch (error) {
      showToast(apiErrorMessage(error, tCommon, "csvImportErrors", t("toasts.csvImportFailed")), "error");
      throw error;
    }
  }

  return (
    <ColumnMappingModal<EventCsvTargetField, EventImportPreview>
      open={open}
      onClose={onClose}
      title={t("importModal.title")}
      description={t("importModal.description")}
      targets={targets}
      loadPreview={loadImportPreview}
      onImport={runImport}
      errorMessage={(error) => apiErrorMessage(error, tCommon, "csvImportErrors", t("toasts.previewFailed"))}
      help={
        <details className="card import-help-card">
          <summary className="import-help-summary">
            <span>
              {t("importModal.showFormat")}
              <HelpPopover topic={t("importModal.title")} docs={{ page: "termine", anchor: "csv-import" }}>
                {t("help.csvImport")}
              </HelpPopover>
            </span>
            <span className="muted">{t("importModal.requiredFields")}</span>
          </summary>
          <div className="import-help-body">
            <p className="muted">{t("importModal.formatHelp")}</p>
            <pre>{`Startdatum;Enddatum;Tag;Titel;Beschreibung;Teilnehmerzahl
2026-04-29;;Sitzung;Leiterrunde;Planung Sommerlager;8
12.07.2026;18.07.2026;Lager;Sommerlager;;42`}</pre>
          </div>
        </details>
      }
      previewColumns={[
        t("importModal.previewColumns.number"),
        t("importModal.previewColumns.startDate"),
        t("importModal.previewColumns.endDate"),
        t("importModal.previewColumns.tag"),
        t("importModal.previewColumns.title"),
        t("importModal.previewColumns.description"),
        t("importModal.previewColumns.participants"),
        t("importModal.previewColumns.status"),
      ]}
      renderSummary={(preview) => (
        <>
          <Badge variant="success">{t("importModal.valid", { count: preview.valid_count })}</Badge>
          {preview.error_count > 0 && <Badge variant="danger">{t("importModal.withErrors", { count: preview.error_count })}</Badge>}
          <span className="pill">{t("importModal.totalRows", { count: preview.rows.length })}</span>
        </>
      )}
      renderRows={(preview) =>
        preview.rows.map((row) => (
          <tr key={row.row_number} className={row.error ? "table-row-error" : undefined}>
            <td>{row.row_number}</td>
            <td>{row.event_date ? formatDate(row.event_date) : <span className="muted">–</span>}</td>
            <td>{row.event_end_date ? formatDate(row.event_end_date) : <span className="muted">–</span>}</td>
            <td>{row.tag ? <span className="pill">{row.tag}</span> : <span className="muted">–</span>}</td>
            <td>{row.title ?? <span className="muted">–</span>}</td>
            <td>{row.description ?? <span className="muted">–</span>}</td>
            <td>{row.participant_count ?? <span className="muted">–</span>}</td>
            <td>
              {row.error ? (
                <Badge variant="danger">{csvRowError(row)}</Badge>
              ) : (
                <Badge variant="success">{t("importModal.rowValid")}</Badge>
              )}
            </td>
          </tr>
        ))
      }
      canImport={(preview) => preview.rows.length > 0 && preview.error_count === 0}
      importLabel={(preview) => t("importModal.importRows", { count: preview.valid_count })}
    />
  );
}
