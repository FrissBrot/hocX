"use client";

import "@/app/styles/event-import.css";
import { ReactNode, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { useEventImportSelection } from "@/components/events/use-event-import-selection";
import { ColumnMap, ColumnMappingModal } from "@/components/import/column-mapping-modal";
import { ImportFormat, ImportFormatColumn, ImportFormatExample } from "@/components/import/import-format-example";
import { Badge } from "@/components/ui/badge";
import { HelpPopover } from "@/components/ui/help-popover";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatDate } from "@/lib/utils/format";
import type { EventImportOptions, EventImportPreview, EventImportResult } from "@/types/api";

/**
 * Termin-Import aus CSV oder XLSX mit Spaltenzuordnung (gemeinsamer ColumnMappingModal), genutzt
 * von der Terminseite (event-manager.tsx) und vom Einrichtungs-Assistenten (Schritt «Termine»).
 *
 * Seit 1.15 alle Felder eines Termins im selben Format wie der CSV/Excel-Export der Terminseite
 * (Backend `services/event_table_format.py`). Die Zielfelder kommen aus `GET /api/events/import-format`
 * (Spaltenköpfe in der Sprache der Person, Spezialfelder mit dem eigenen Namen des Mandanten,
 * ausgeblendete fehlen) - dieselbe Definition zeigt «Beispiel anzeigen».
 */
export const EVENT_IMPORT_FIELDS = [
  "title", "event_date", "event_end_date", "start_time", "end_time", "tag", "location", "description", "program",
  "participant_count", "is_cancelled", "organizer_ids", "leadership_ids", "participant_ids", "spezial1_ids", "spezial2_ids",
  "spezial3_ids", "spezial_text1", "spezial_text2", "spezial_text3", "spezial_time1", "spezial_time2", "spezial_count1",
  "spezial_count2", "spezial_count3",
] as const;
export type EventCsvTargetField = (typeof EVENT_IMPORT_FIELDS)[number];
const REQUIRED_FIELDS: readonly string[] = ["title", "event_date"];

/** Zielfelder der Zuordnung aus der Spaltendefinition des Backends (nur bekannte Felder). */
export function eventCsvTargetFields(columns: ImportFormatColumn[]): { field: EventCsvTargetField; label: string; required?: boolean }[] {
  return columns
    .filter((column): column is ImportFormatColumn & { field: EventCsvTargetField } => (EVENT_IMPORT_FIELDS as readonly string[]).includes(column.field))
    .map((column) => ({ field: column.field, label: column.header, required: column.required || undefined }));
}

/** Rückfall, wenn die Spaltendefinition nicht geladen werden konnte: Feldnamen als Spaltenköpfe. */
function fallbackFormat(): ImportFormat {
  return { columns: EVENT_IMPORT_FIELDS.map((field) => ({ field, header: field, format: "text", required: REQUIRED_FIELDS.includes(field) })), rows: [] };
}

function importBody(file: File, columnMap: ColumnMap<EventCsvTargetField> | null, options?: EventImportOptions): FormData {
  const body = new FormData();
  body.append("file", file);
  if (columnMap) body.append("column_map", JSON.stringify(columnMap));
  if (options) body.append("options", JSON.stringify(options));
  return body;
}

type PreviewRow = EventImportPreview["rows"][number];

function Empty() {
  return <span className="muted">–</span>;
}

export function EventImportDialog({
  open,
  onClose,
  onImported,
  onShowBatches,
  onUndo,
  onFreeImport,
}: {
  open: boolean;
  onClose: () => void;
  onImported: (result: EventImportResult) => void;
  /** «Frühere Importe»: schliesst diesen Dialog und öffnet die Übersicht (kein Dialog im Dialog). */
  onShowBatches?: () => void;
  /** Aktion «Rückgängig» im Toast nach dem Import (öffnet die Rückfrage des Stapels). */
  onUndo?: (batchId: string) => void;
  /** «Liste ohne Vorlage deuten»: schliesst diesen Dialog und öffnet die freie Liste (1.19 I2). */
  onFreeImport?: () => void;
}) {
  const t = useTranslations("events");
  const tImp = useTranslations("eventImport");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const confirm = useConfirm();
  // Auswahl und Entscheidungen zur aktuellen Vorschau (1.19 I1): umgeschaltete Zeilen gegenüber der
  // Standard-Auswahl, Entscheidung je neuem Tag, Orts-Vorschläge übernehmen
  const [preview, setPreview] = useState<EventImportPreview | null>(null);
  const choice = useEventImportSelection();
  // Spaltendefinition einmal je Öffnen laden; die Zuordnung erscheint erst danach (Vorschläge
  // brauchen die Zielfelder schon bei der ersten Vorschau).
  const [format, setFormat] = useState<ImportFormat | null>(null);
  useEffect(() => {
    if (!open) return;
    let active = true;
    browserApiFetch<ImportFormat>("/api/events/import-format")
      .then((loaded) => active && setFormat(loaded))
      .catch(() => active && setFormat(fallbackFormat()));
    return () => {
      active = false;
    };
  }, [open]);
  const targets = useMemo(() => eventCsvTargetFields(format?.columns ?? []), [format]);
  const labelOf = useMemo(() => new Map(targets.map((target) => [target.field as string, target.label])), [targets]);

  // Übersetzbarer Zeilenfehler aus der Vorschau (error_code + Parameter), sonst Backend-Text.
  function csvRowError(row: EventImportPreview["rows"][number]): string {
    if (row.error_code && tImp.has(`csvErrors.${row.error_code}`)) {
      return tImp(`csvErrors.${row.error_code}`, (row.error_params ?? {}) as Record<string, string | number>);
    }
    return row.error ?? "";
  }

  // Kurzbeschreibung je Spalte (events.importModal.fieldHelp.<feld>, Spezialfelder gemeinsam)
  function describeColumn(column: ImportFormatColumn): string {
    const key = column.field.startsWith("spezial") ? "special" : column.field;
    return tImp.has(`importModal.fieldHelp.${key}`) ? tImp(`importModal.fieldHelp.${key}`) : "";
  }

  function warningText(warning: { code: string; params: Record<string, string | number> }): string {
    return tImp.has(`csvWarnings.${warning.code}`) ? tImp(`csvWarnings.${warning.code}`, warning.params) : warning.code;
  }

  async function loadImportPreview(file: File, columnMap: ColumnMap<EventCsvTargetField> | null) {
    return browserApiFetch<EventImportPreview>("/api/events/import-csv/preview", { method: "POST", body: importBody(file, columnMap) });
  }

  function handlePreview(next: EventImportPreview) {
    // Neue Datei oder neue Zuordnung: Auswahl zurück auf den Vorschlag, Entscheidungen zu Tags bleiben,
    // soweit es die Tags noch gibt
    setPreview(next);
    choice.reset(next);
  }

  async function runImport(file: File, columnMap: ColumnMap<EventCsvTargetField>) {
    if (!preview) return;
    // Teilimport nur nach ausdrücklicher Wahl (E8), neue Kategorien nur nach Rückfrage (E10)
    const parts = choice.confirmParts(preview);
    if (parts) {
      const ok = await confirm({
        title: tImp("importModal.confirm.title"),
        message: parts.join("\n"),
        confirmLabel: tImp("importModal.confirm.action"),
        cancelLabel: tImp("importModal.confirm.back"),
      });
      if (!ok) throw new Error("cancelled"); // i18n-ok: interner Abbruch, nie angezeigt (ColumnMappingModal fängt ihn)
    }
    try {
      const result = await browserApiFetch<EventImportResult>("/api/events/import-csv", {
        method: "POST",
        body: importBody(file, columnMap, choice.options(preview)),
        timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      const batchId = result.batch_id;
      const message = result.skipped_duplicate_rows.length > 0
        ? t("toasts.importedPartly", { count: result.created_count, duplicates: result.skipped_duplicate_rows.length })
        : t("toasts.importedCount", { count: result.created_count });
      showToast(
        message,
        result.created_count > 0 ? "success" : "info",
        batchId && onUndo ? { action: { label: tImp("importBatches.undo"), onClick: () => onUndo(batchId) } } : undefined,
      );
      onImported(result);
    } catch (error) {
      showToast(apiErrorMessage(error, tCommon, "csvImportErrors", t("toasts.csvImportFailed")), "error");
      throw error;
    }
  }

  function statusBadge(row: PreviewRow): ReactNode {
    if (row.error) return <Badge variant="danger">{csvRowError(row)}</Badge>;
    if (row.status === "duplicate" && row.duplicate) {
      return (
        <Badge variant="neutral">
          {row.duplicate.kind === "existing"
            ? tImp("importModal.duplicateExisting", { title: row.duplicate.title })
            : tImp("importModal.duplicateInFile", { row: row.duplicate.row_number })}
        </Badge>
      );
    }
    if (row.location_suggestion) return <Badge variant="warning">{tImp("importModal.locationCheck")}</Badge>;
    return <Badge variant="success">{tImp("importModal.rowValid")}</Badge>;
  }

  /** Hinweis über der Tabelle, wenn nichts oder nur Dubletten übernommen würden (Design 1.19 Nr. 121). */
  function previewNotice(current: EventImportPreview): ReactNode {
    const total = current.rows.length;
    if (total === 0) return null;
    const errors = current.rows.filter((row) => row.error);
    if (errors.length === total) {
      const sameMissingDate = errors.every((row) => row.error_code === "startDateMissing");
      return (
        <StatusBanner
          tone="warning"
          message={sameMissingDate ? tImp("importModal.noneUsable.startDate", { count: total, column: labelOf.get("event_date") ?? "" }) : tImp("importModal.noneUsable.generic", { count: total })}
        />
      );
    }
    if ((current.duplicate_count ?? 0) === total) return <StatusBanner tone="info" message={tImp("importModal.allDuplicates", { count: total })} />;
    return null;
  }

  return (
    <ColumnMappingModal<EventCsvTargetField, EventImportPreview>
      open={open && format !== null}
      onClose={onClose}
      title={tImp("importModal.title")}
      description={tImp("importModal.description")}
      targets={targets}
      loadPreview={loadImportPreview}
      onImport={runImport}
      errorMessage={(error) => apiErrorMessage(error, tCommon, "csvImportErrors", t("toasts.previewFailed"))}
      help={
        <>
        <ImportFormatExample
          loadFormat={() => (format ? Promise.resolve(format) : browserApiFetch<ImportFormat>("/api/events/import-format"))}
          describe={describeColumn}
          downloads={{ csv: "/api/events/import-template?format=csv", xlsx: "/api/events/import-template?format=xlsx" }}
          intro={
            <p className="muted">
              {tImp("importModal.formatHelp")}
              <HelpPopover topic={tImp("importModal.title")} docs={{ page: "termine", anchor: "csv-import" }}>
                {t("help.csvImport")}
              </HelpPopover>
            </p>
          }
          summaryExtra={tImp("importModal.requiredFields")}
        />
        </>
      }
      onPreview={handlePreview}
      secondaryAction={
        onShowBatches || onFreeImport ? (
          <span className="event-import-footer-links">
            {onShowBatches ? (
              <button type="button" className="button-secondary button-ghost" onClick={onShowBatches} data-help-id="events.import_batches">
                {tImp("importBatches.open")}
              </button>
            ) : null}
            {onShowBatches && onFreeImport ? <span className="muted" aria-hidden="true">·</span> : null}
            {onFreeImport ? (
              <button type="button" className="button-secondary button-ghost" onClick={onFreeImport} data-help-id="events.import_free">
                {tImp("freeImport.open")}
              </button>
            ) : null}
          </span>
        ) : null
      }
      options={
        preview ? (
          <>
            {previewNotice(preview)}
            {choice.decisionsPanel(preview)}
          </>
        ) : null
      }
      footerNote={(current) => {
        const { selected, skipped } = choice.selection(current);
        return tImp("importModal.selectionSummary", { selected: selected.length, total: current.rows.length, skipped });
      }}
      previewColumns={[
        tImp("importModal.previewColumns.select"),
        tImp("importModal.previewColumns.title"),
        tImp("importModal.previewColumns.date"),
        tImp("importModal.previewColumns.time"),
        tImp("importModal.previewColumns.location"),
        tImp("importModal.previewColumns.tag"),
        tImp("importModal.previewColumns.status"),
      ]}
      renderSummary={(preview) => {
        const warnings = preview.rows.reduce((sum, row) => sum + (row.warnings?.length ?? 0), 0);
        const duplicates = preview.duplicate_count ?? 0;
        return (
          <>
            <Badge variant="success">{tImp("importModal.valid", { count: preview.valid_count - duplicates })}</Badge>
            {preview.error_count > 0 && <Badge variant="danger">{tImp("importModal.withErrors", { count: preview.error_count })}</Badge>}
            {duplicates > 0 && <Badge variant="neutral">{tImp("importModal.withDuplicates", { count: duplicates })}</Badge>}
            {warnings > 0 && <Badge variant="warning">{tImp("importModal.withWarnings", { count: warnings })}</Badge>}
            <span className="pill">{tImp("importModal.totalRows", { count: preview.rows.length })}</span>
          </>
        );
      }}
      renderRows={(preview) =>
        preview.rows.map((row) => {
          const people = Object.values(row.people ?? {}).flat();
          const extra = (row.extra_fields ?? []).map((field) => labelOf.get(field) ?? field);
          const time = [row.start_time, row.end_time].filter(Boolean).join("–");
          // Weitere Angaben der Zeile als ruhige zweite Zeile unter dem Titel (statt eigener Spalten)
          const more = [
            row.participant_count != null ? tImp("importModal.participantsCount", { count: row.participant_count }) : null,
            people.length ? tImp("importModal.peopleCount", { count: people.length }) : null,
            ...extra,
          ].filter((value): value is string => Boolean(value));
          return (
            <tr key={row.row_number} className={row.error ? "table-row-error" : choice.isSelected(row) ? undefined : "table-row-skipped"}>
              <td>
                <input
                  type="checkbox"
                  checked={choice.isSelected(row)}
                  disabled={Boolean(row.error)}
                  onChange={() => choice.toggleRow(row)}
                  aria-label={tImp("importModal.selectRow", { row: row.row_number })}
                />
              </td>
              <td>
                <div className="event-import-title-cell">
                  <span>{row.title ?? <Empty />}</span>
                  {more.length ? <span className="muted event-import-title-sub">{more.join(" · ")}</span> : null}
                </div>
              </td>
              <td className="num">
                {row.event_date ? formatDate(row.event_date) : <Empty />}
                {row.event_end_date ? ` – ${formatDate(row.event_end_date)}` : null}
              </td>
              <td className="num">{time || <Empty />}</td>
              <td>
                {row.location ?? <Empty />}
                {row.location_suggestion ? (
                  <small className="muted event-import-suggestion">{tImp("importModal.locationSuggestion", { location: row.location_suggestion })}</small>
                ) : null}
              </td>
              <td>
                {row.tag ? <span className="pill">{row.tag_new && !row.error ? tImp("importModal.tagNewNamed", { tag: row.tag }) : row.tag}</span> : <Empty />}
              </td>
              <td>
                <div className="event-import-status">
                  {statusBadge(row)}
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
      canImport={(current) => {
        const { selected, missingDecision } = choice.selection(current);
        return selected.length > 0 && !missingDecision;
      }}
      importLabel={(current) => tImp("importModal.takeOver", { count: choice.selection(current).selected.length })}
    />
  );
}
