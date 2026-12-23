"use client";

import { ReactNode, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { ColumnMap, ColumnMappingModal } from "@/components/import/column-mapping-modal";
import { ImportFormat, ImportFormatColumn, ImportFormatExample } from "@/components/import/import-format-example";
import { Badge } from "@/components/ui/badge";
import { HelpPopover } from "@/components/ui/help-popover";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatDate } from "@/lib/utils/format";
import type { EventImportOptions, EventImportPreview, EventImportResult, EventImportTagDecision } from "@/types/api";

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
// Auswahlwert der Tag-Entscheidung: «create», «clear» oder «map:<Tag>»
type TagChoice = string;

/** Standard-Auswahl einer Zeile (1.19 I1, E8): bereit = gewählt, Dublette = abgewählt, Fehler nie. */
function defaultSelected(row: PreviewRow): boolean {
  return !row.error && (row.status ?? "ready") === "ready";
}

function decisionOf(choice: TagChoice | undefined): EventImportTagDecision | null {
  if (!choice) return null;
  if (choice === "create" || choice === "clear") return { action: choice };
  return choice.startsWith("map:") ? { action: "map", tag: choice.slice(4) } : null;
}

function Empty() {
  return <span className="muted">–</span>;
}

export function EventImportDialog({
  open,
  onClose,
  onImported,
  onShowBatches,
  onUndo,
}: {
  open: boolean;
  onClose: () => void;
  onImported: (result: EventImportResult) => void;
  /** «Frühere Importe»: schliesst diesen Dialog und öffnet die Übersicht (kein Dialog im Dialog). */
  onShowBatches?: () => void;
  /** Aktion «Rückgängig» im Toast nach dem Import (öffnet die Rückfrage des Stapels). */
  onUndo?: (batchId: string) => void;
}) {
  const t = useTranslations("events");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const confirm = useConfirm();
  // Auswahl und Entscheidungen zur aktuellen Vorschau (1.19 I1): umgeschaltete Zeilen gegenüber der
  // Standard-Auswahl, Entscheidung je neuem Tag, Orts-Vorschläge übernehmen
  const [preview, setPreview] = useState<EventImportPreview | null>(null);
  const [toggled, setToggled] = useState<Set<number>>(new Set());
  const [tagChoices, setTagChoices] = useState<Record<string, TagChoice>>({});
  const [applyLocations, setApplyLocations] = useState(true);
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
    if (row.error_code && t.has(`csvErrors.${row.error_code}`)) {
      return t(`csvErrors.${row.error_code}`, (row.error_params ?? {}) as Record<string, string | number>);
    }
    return row.error ?? "";
  }

  // Kurzbeschreibung je Spalte (events.importModal.fieldHelp.<feld>, Spezialfelder gemeinsam)
  function describeColumn(column: ImportFormatColumn): string {
    const key = column.field.startsWith("spezial") ? "special" : column.field;
    return t.has(`importModal.fieldHelp.${key}`) ? t(`importModal.fieldHelp.${key}`) : "";
  }

  function warningText(warning: { code: string; params: Record<string, string | number> }): string {
    return t.has(`csvWarnings.${warning.code}`) ? t(`csvWarnings.${warning.code}`, warning.params) : warning.code;
  }

  async function loadImportPreview(file: File, columnMap: ColumnMap<EventCsvTargetField> | null) {
    return browserApiFetch<EventImportPreview>("/api/events/import-csv/preview", { method: "POST", body: importBody(file, columnMap) });
  }

  function handlePreview(next: EventImportPreview) {
    // Neue Datei oder neue Zuordnung: Auswahl zurück auf den Vorschlag, Entscheidungen zu Tags bleiben,
    // soweit es die Tags noch gibt
    setPreview(next);
    setToggled(new Set());
    const keys = new Set((next.new_tags ?? []).map((tag) => tag.key));
    setTagChoices((current) => Object.fromEntries(Object.entries(current).filter(([key]) => keys.has(key))));
  }

  function isSelected(row: PreviewRow): boolean {
    if (row.error) return false;
    return toggled.has(row.row_number) ? !defaultSelected(row) : defaultSelected(row);
  }

  function toggleRow(row: PreviewRow) {
    setToggled((current) => {
      const next = new Set(current);
      if (next.has(row.row_number)) next.delete(row.row_number);
      else next.add(row.row_number);
      return next;
    });
  }

  function selection(current: EventImportPreview) {
    const selected = current.rows.filter(isSelected);
    const neededTags = new Set(selected.filter((row) => row.tag_new && row.tag_key).map((row) => row.tag_key as string));
    const missingDecision = [...neededTags].some((key) => !decisionOf(tagChoices[key]));
    const createdTags = [...neededTags].filter((key) => tagChoices[key] === "create").length;
    return { selected, skipped: current.rows.length - selected.length, neededTags, missingDecision, createdTags };
  }

  function importOptions(current: EventImportPreview): EventImportOptions {
    const { selected, neededTags } = selection(current);
    const decisions: Record<string, EventImportTagDecision> = {};
    for (const key of neededTags) {
      const decision = decisionOf(tagChoices[key]);
      if (decision) decisions[key] = decision;
    }
    return {
      selected_rows: selected.map((row) => row.row_number),
      allow_duplicate_rows: selected.filter((row) => row.status === "duplicate").map((row) => row.row_number),
      tag_decisions: decisions,
      apply_location_suggestions: applyLocations,
    };
  }

  async function runImport(file: File, columnMap: ColumnMap<EventCsvTargetField>) {
    if (!preview) return;
    const { selected, skipped, createdTags } = selection(preview);
    if (skipped > 0 || createdTags > 0) {
      // Teilimport nur nach ausdrücklicher Wahl (E8), neue Kategorien nur nach Rückfrage (E10)
      const parts = [t("importModal.confirm.create", { count: selected.length })];
      if (skipped > 0) parts.push(t("importModal.confirm.skip", { count: skipped }));
      if (createdTags > 0) parts.push(t("importModal.confirm.newTags", { count: createdTags }));
      const ok = await confirm({ title: t("importModal.confirm.title"), message: parts.join(" · "), confirmLabel: t("importModal.confirm.action") });
      if (!ok) throw new Error("cancelled"); // i18n-ok: interner Abbruch, nie angezeigt (ColumnMappingModal fängt ihn)
    }
    try {
      const result = await browserApiFetch<EventImportResult>("/api/events/import-csv", {
        method: "POST",
        body: importBody(file, columnMap, importOptions(preview)),
        timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      const batchId = result.batch_id;
      const message = result.skipped_duplicate_rows.length > 0
        ? t("toasts.importedPartly", { count: result.created_count, duplicates: result.skipped_duplicate_rows.length })
        : t("toasts.importedCount", { count: result.created_count });
      showToast(
        message,
        result.created_count > 0 ? "success" : "info",
        batchId && onUndo ? { action: { label: t("importBatches.undo"), onClick: () => onUndo(batchId) } } : undefined,
      );
      onImported(result);
    } catch (error) {
      showToast(apiErrorMessage(error, tCommon, "csvImportErrors", t("toasts.csvImportFailed")), "error");
      throw error;
    }
  }

  function tagChoiceLabel(choice: TagChoice): string {
    if (choice === "create") return t("importModal.decisions.create");
    if (choice === "clear") return t("importModal.decisions.clear");
    return t("importModal.decisions.mapTo", { tag: choice.slice(4) });
  }

  function decisionsPanel(current: EventImportPreview): ReactNode {
    const newTags = current.new_tags ?? [];
    const suggestions = current.rows.filter((row) => !row.error && row.location_suggestion).length;
    if (newTags.length === 0 && suggestions === 0) return null;
    const choices: TagChoice[] = ["create", "clear", ...(current.known_tags ?? []).map((tag) => `map:${tag}`)];
    return (
      <fieldset className="tabular-import-mapping event-import-decisions">
        <legend className="field-label">{t("importModal.decisions.title")}</legend>
        {newTags.map((tag) => (
          <label key={tag.key} className="event-import-decision-row">
            <span>{t("importModal.decisions.newTag", { tag: tag.value, count: tag.count })}</span>
            <SearchableSelect
              className={!tagChoices[tag.key] ? "mapping-unmapped" : undefined}
              options={choices}
              getId={(choice) => choice}
              getLabel={tagChoiceLabel}
              value={tagChoices[tag.key] ?? null}
              onChange={(choice) => setTagChoices((existing) => ({ ...existing, [tag.key]: choice ?? "" }))}
              nullLabel={t("importModal.decisions.choose")}
            />
          </label>
        ))}
        {suggestions > 0 ? (
          <label className="checkbox-row">
            <input type="checkbox" checked={applyLocations} onChange={(event) => setApplyLocations(event.target.checked)} />
            <span>{t("importModal.decisions.locations", { count: suggestions })}</span>
          </label>
        ) : null}
      </fieldset>
    );
  }

  function statusBadge(row: PreviewRow): ReactNode {
    if (row.error) return <Badge variant="danger">{csvRowError(row)}</Badge>;
    if (row.status === "duplicate" && row.duplicate) {
      return (
        <Badge variant="neutral">
          {row.duplicate.kind === "existing"
            ? t("importModal.duplicateExisting", { title: row.duplicate.title })
            : t("importModal.duplicateInFile", { row: row.duplicate.row_number })}
        </Badge>
      );
    }
    return <Badge variant="success">{t("importModal.rowValid")}</Badge>;
  }

  return (
    <ColumnMappingModal<EventCsvTargetField, EventImportPreview>
      open={open && format !== null}
      onClose={onClose}
      title={t("importModal.title")}
      description={t("importModal.description")}
      targets={targets}
      loadPreview={loadImportPreview}
      onImport={runImport}
      errorMessage={(error) => apiErrorMessage(error, tCommon, "csvImportErrors", t("toasts.previewFailed"))}
      help={
        <ImportFormatExample
          loadFormat={() => (format ? Promise.resolve(format) : browserApiFetch<ImportFormat>("/api/events/import-format"))}
          describe={describeColumn}
          downloads={{ csv: "/api/events/import-template?format=csv", xlsx: "/api/events/import-template?format=xlsx" }}
          intro={
            <p className="muted">
              {t("importModal.formatHelp")}
              <HelpPopover topic={t("importModal.title")} docs={{ page: "termine", anchor: "csv-import" }}>
                {t("help.csvImport")}
              </HelpPopover>
            </p>
          }
          summaryExtra={t("importModal.requiredFields")}
        />
      }
      onPreview={handlePreview}
      secondaryAction={
        onShowBatches ? (
          <button type="button" className="button-secondary button-ghost" onClick={onShowBatches} data-help-id="events.import_batches">
            {t("importBatches.open")}
          </button>
        ) : null
      }
      options={preview ? decisionsPanel(preview) : null}
      footerNote={(current) => {
        const { selected, skipped } = selection(current);
        return t("importModal.selectionSummary", { selected: selected.length, total: current.rows.length, skipped });
      }}
      previewColumns={[
        t("importModal.previewColumns.select"),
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
        const duplicates = preview.duplicate_count ?? 0;
        return (
          <>
            <Badge variant="success">{t("importModal.valid", { count: preview.valid_count - duplicates })}</Badge>
            {preview.error_count > 0 && <Badge variant="danger">{t("importModal.withErrors", { count: preview.error_count })}</Badge>}
            {duplicates > 0 && <Badge variant="neutral">{t("importModal.withDuplicates", { count: duplicates })}</Badge>}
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
            <tr key={row.row_number} className={row.error ? "table-row-error" : isSelected(row) ? undefined : "table-row-skipped"}>
              <td>
                <input
                  type="checkbox"
                  checked={isSelected(row)}
                  disabled={Boolean(row.error)}
                  onChange={() => toggleRow(row)}
                  aria-label={t("importModal.selectRow", { row: row.row_number })}
                />
              </td>
              <td>{row.row_number}</td>
              <td>{row.event_date ? formatDate(row.event_date) : <Empty />}</td>
              <td>{row.event_end_date ? formatDate(row.event_end_date) : <Empty />}</td>
              <td>{time || <Empty />}</td>
              <td>{row.tag ? <span className="pill">{row.tag}</span> : <Empty />}</td>
              <td>{row.title ?? <Empty />}</td>
              <td>
                {row.location ?? <Empty />}
                {row.location_suggestion ? (
                  <small className="muted event-import-suggestion">{t("importModal.locationSuggestion", { location: row.location_suggestion })}</small>
                ) : null}
              </td>
              <td>{row.participant_count ?? <Empty />}</td>
              <td title={people.join(", ") || undefined}>{people.length ? t("importModal.peopleCount", { count: people.length }) : <Empty />}</td>
              <td>{extra.length ? extra.join(", ") : <Empty />}</td>
              <td>
                <div className="event-import-status">
                  {statusBadge(row)}
                  {row.tag_new && !row.error ? <Badge variant="warning">{t("importModal.tagNew")}</Badge> : null}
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
        const { selected, missingDecision } = selection(current);
        return selected.length > 0 && !missingDecision;
      }}
      importLabel={(current) => t("importModal.importRows", { count: selection(current).selected.length })}
    />
  );
}
