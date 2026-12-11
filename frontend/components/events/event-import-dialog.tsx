"use client";

import { useMemo } from "react";
import { useTranslations } from "next-intl";

import { ColumnMap, ColumnMappingModal } from "@/components/import/column-mapping-modal";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { HelpPopover } from "@/components/ui/help-popover";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { useEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import { formatDate } from "@/lib/utils/format";
import type { EventImportPreview, EventSummary } from "@/types/api";

/**
 * Termin-Import aus CSV oder XLSX mit Spaltenzuordnung (gemeinsamer ColumnMappingModal), genutzt
 * von der Terminseite (event-manager.tsx) und vom Einrichtungs-Assistenten (Schritt «Termine»).
 *
 * Seit 1.15 alle Felder eines Termins im selben Format wie der CSV/Excel-Export der Terminseite
 * (Backend `services/event_table_format.py`): Spaltenköpfe aus `documentPdf.eventImport.col.*`,
 * Spezialfelder mit dem eigenen Namen des Mandanten, ausgeblendete Spezialfelder fehlen.
 */
export const EVENT_IMPORT_FIELDS = [
  "title", "event_date", "event_end_date", "start_time", "end_time", "tag", "location", "description", "program",
  "participant_count", "is_cancelled", "organizer_ids", "leadership_ids", "participant_ids", "spezial1_ids", "spezial2_ids",
  "spezial3_ids", "spezial_text1", "spezial_text2", "spezial_text3", "spezial_time1", "spezial_time2", "spezial_count1",
  "spezial_count2", "spezial_count3",
] as const;
export type EventCsvTargetField = (typeof EVENT_IMPORT_FIELDS)[number];
type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

const REQUIRED_FIELDS: readonly EventCsvTargetField[] = ["title", "event_date"];

/** Hilfetext je Feld (events.importModal.columnHelp.<art>). */
function helpKind(field: EventCsvTargetField): string {
  if (field === "title") return "title";
  if (field === "event_date") return "startDate";
  if (field === "event_end_date") return "endDate";
  if (field === "tag") return "tag";
  if (field === "is_cancelled") return "cancelled";
  if (field === "description" || field === "program") return "markdown";
  if (field.endsWith("_time") || field.startsWith("spezial_time")) return "time";
  if (field === "participant_count" || field.startsWith("spezial_count")) return "count";
  if (field.endsWith("_ids")) return "people";
  return "text";
}

export function eventCsvTargetFields(
  tPdf: TFunc,
  label: (field: string, fallback: string) => string,
  hidden: (field: string) => boolean,
): { field: EventCsvTargetField; label: string; required?: boolean }[] {
  return EVENT_IMPORT_FIELDS.filter((field) => !hidden(field)).map((field) => ({
    field,
    label: label(field, tPdf(`eventImport.col.${field}`)),
    required: REQUIRED_FIELDS.includes(field) || undefined,
  }));
}

function importBody(file: File, columnMap: ColumnMap<EventCsvTargetField> | null): FormData {
  const body = new FormData();
  body.append("file", file);
  if (columnMap) body.append("column_map", JSON.stringify(columnMap));
  return body;
}

function Empty() {
  return <span className="muted">–</span>;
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
  const tPdf = useTranslations("documentPdf");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const eventFields = useEventFieldConfig();
  const targets = useMemo(() => eventCsvTargetFields(tPdf, eventFields.label, eventFields.hidden), [tPdf, eventFields.label, eventFields.hidden]);
  const labelOf = useMemo(() => new Map(targets.map((target) => [target.field as string, target.label])), [targets]);

  // Übersetzbarer Zeilenfehler aus der Vorschau (error_code + Parameter), sonst Backend-Text.
  function csvRowError(row: EventImportPreview["rows"][number]): string {
    if (row.error_code && t.has(`csvErrors.${row.error_code}`)) {
      return t(`csvErrors.${row.error_code}`, (row.error_params ?? {}) as Record<string, string | number>);
    }
    return row.error ?? "";
  }

  function warningText(warning: { code: string; params: Record<string, string | number> }): string {
    return t.has(`csvWarnings.${warning.code}`) ? t(`csvWarnings.${warning.code}`, warning.params) : warning.code;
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

  const templateLinks = (
    <>
      <a className="button-secondary button-ghost" href="/api/events/import-template?format=xlsx" download>
        {t("importModal.templateXlsx")}
      </a>
      <a className="button-secondary button-ghost" href="/api/events/import-template?format=csv" download>
        {t("importModal.templateCsv")}
      </a>
    </>
  );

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
      secondaryAction={templateLinks}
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
            <DataTable columns={[t("importModal.columnName"), t("importModal.columnContent")]}>
              {targets.map((target) => (
                <tr key={target.field}>
                  <td>
                    <code>{target.label}</code>
                  </td>
                  <td>{t(`importModal.columnHelp.${helpKind(target.field)}`)}</td>
                </tr>
              ))}
            </DataTable>
          </div>
        </details>
      }
      previewColumns={[
        t("importModal.previewColumns.number"),
        t("importModal.previewColumns.startDate"),
        t("importModal.previewColumns.endDate"),
        t("importModal.previewColumns.time"),
        t("importModal.previewColumns.tag"),
        t("importModal.previewColumns.title"),
        t("importModal.previewColumns.location"),
        t("importModal.previewColumns.participants"),
        t("importModal.previewColumns.people"),
        t("importModal.previewColumns.more"),
        t("importModal.previewColumns.status"),
      ]}
      renderSummary={(preview) => {
        const warnings = preview.rows.reduce((sum, row) => sum + (row.warnings?.length ?? 0), 0);
        return (
          <>
            <Badge variant="success">{t("importModal.valid", { count: preview.valid_count })}</Badge>
            {preview.error_count > 0 && <Badge variant="danger">{t("importModal.withErrors", { count: preview.error_count })}</Badge>}
            {warnings > 0 && <Badge variant="warning">{t("importModal.withWarnings", { count: warnings })}</Badge>}
            <span className="pill">{t("importModal.totalRows", { count: preview.rows.length })}</span>
          </>
        );
      }}
      renderRows={(preview) =>
        preview.rows.map((row) => {
          const people = Object.values(row.people ?? {}).flat();
          const extra = (row.extra_fields ?? []).map((field) => labelOf.get(field) ?? field);
          const time = [row.start_time, row.end_time].filter(Boolean).join("–");
          return (
            <tr key={row.row_number} className={row.error ? "table-row-error" : undefined}>
              <td>{row.row_number}</td>
              <td>{row.event_date ? formatDate(row.event_date) : <Empty />}</td>
              <td>{row.event_end_date ? formatDate(row.event_end_date) : <Empty />}</td>
              <td>{time || <Empty />}</td>
              <td>{row.tag ? <span className="pill">{row.tag}</span> : <Empty />}</td>
              <td>{row.title ?? <Empty />}</td>
              <td>{row.location ?? <Empty />}</td>
              <td>{row.participant_count ?? <Empty />}</td>
              <td title={people.join(", ") || undefined}>{people.length ? t("importModal.peopleCount", { count: people.length }) : <Empty />}</td>
              <td>{extra.length ? extra.join(", ") : <Empty />}</td>
              <td>
                <div className="event-import-status">
                  {row.error ? (
                    <Badge variant="danger">{csvRowError(row)}</Badge>
                  ) : (
                    <Badge variant="success">{t("importModal.rowValid")}</Badge>
                  )}
                  {row.is_cancelled ? <Badge variant="neutral">{t("columns.cancelled")}</Badge> : null}
                  {(row.warnings ?? []).map((warning, index) => (
                    <Badge key={`${warning.code}-${index}`} variant="warning">
                      {warningText(warning)}
                    </Badge>
                  ))}
                </div>
              </td>
            </tr>
          );
        })
      }
      canImport={(preview) => preview.rows.length > 0 && preview.error_count === 0}
      importLabel={(preview) => t("importModal.importRows", { count: preview.valid_count })}
    />
  );
}
