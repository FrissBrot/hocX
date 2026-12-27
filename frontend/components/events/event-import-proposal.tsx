"use client";

import { Fragment, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import type { useEventImportSelection } from "@/components/events/use-event-import-selection";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { formatDate, formatWeekdayDate } from "@/lib/utils/format";
import type { EventFreeImportAnalysis, EventFreeImportAnswers } from "@/types/api";

/**
 * Bausteine der Vorschau eines Terminvorschlags aus einer freien Liste (1.19 I2–I4), gemeinsam für den
 * Dialog «Termine aus einer Liste übernehmen» und das Assistent-Dock:
 * - `ProposalNotices`: was gelesen wurde, Rückfragen (Jahr, Wiederholung) und die Jahr-Annahme.
 * - `EventImportPreviewTable`: Tabelle (breite Ansicht).
 * - `EventImportCards`: Karten (Mobil, Brief 108, und das schmale Dock), Wiederholungen gruppiert.
 * Zahlen und Status kommen vom Server; hier wird nur gezeigt und gewählt.
 */
type Selection = ReturnType<typeof useEventImportSelection>;

const NARROW_QUERY = "(max-width: 640px)";

/** Schmale Ansicht (Smartphone): Karten statt Tabelle. Nur eine der beiden wird gerendert (Screenreader, Tests). */
export function useNarrowView(): boolean {
  const [narrow, setNarrow] = useState(false);
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const query = window.matchMedia(NARROW_QUERY);
    const update = () => setNarrow(query.matches);
    update();
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  }, []);
  return narrow;
}
type Row = EventFreeImportAnalysis["preview"]["rows"][number];

function useRowError() {
  const t = useTranslations("eventImport");
  return (row: Row): string => {
    if (row.error_code && t.has(`csvErrors.${row.error_code}`)) {
      // Zeile der Quelle (Text/Datei/Bild), nicht der Ergebnistabelle
      const params = { ...(row.error_params ?? {}), row: row.source_row ?? row.error_params?.row ?? row.row_number };
      return t(`csvErrors.${row.error_code}`, params as Record<string, string | number>);
    }
    return row.error ?? "";
  };
}

export function RowStatusBadges({ row }: { row: Row }) {
  const t = useTranslations("eventImport");
  const tFree = useTranslations("eventImport.freeImport");
  const rowError = useRowError();
  return (
    <div className="event-import-status">
      {row.error ? <Badge variant="danger">{rowError(row)}</Badge> : null}
      {!row.error && row.status === "duplicate" && row.duplicate ? (
        <Badge variant="neutral">
          {row.duplicate.kind === "existing" ? t("importModal.duplicateExisting", { title: row.duplicate.title }) : t("importModal.duplicateInFile", { row: row.duplicate.row_number })}
        </Badge>
      ) : null}
      {(row.notes ?? []).map((note) => (
        <Badge key={note.code} variant="warning">{tFree(`notes.${note.code}`, note.params)}</Badge>
      ))}
      {!row.error && row.status !== "duplicate" && !(row.notes ?? []).length ? <Badge variant="success">{t("importModal.rowValid")}</Badge> : null}
      {row.tag_new && !row.error ? <Badge variant="warning">{t("importModal.tagNew")}</Badge> : null}
    </div>
  );
}

export function ProposalNotices({
  analysis,
  answers,
  loading,
  onAnswer,
}: {
  analysis: EventFreeImportAnalysis;
  answers: EventFreeImportAnswers;
  loading: boolean;
  onAnswer: (next: EventFreeImportAnswers) => void;
}) {
  const t = useTranslations("eventImport");
  const tFree = useTranslations("eventImport.freeImport");
  const tCommon = useTranslations("common");
  const [drafts, setDrafts] = useState<Record<string, { start: string; end: string }>>({});
  const preview = analysis.preview;
  const yearOptions = analysis.year === null ? [] : [analysis.year - 1, analysis.year, analysis.year + 1];
  return (
    <>
      {analysis.reading?.few_words ? <StatusBanner tone="warning" message={tFree("reading.fewWords", { count: analysis.reading.words })} /> : null}
      {analysis.reading && !analysis.reading.few_words ? <p className="muted">{tFree("reading.checkHint")}</p> : null}

      {analysis.questions.map((question) =>
        question.kind === "year" ? (
          <div key="year" className="event-free-import-question" role="group" aria-label={tFree("questions.yearTitle")}>
            <StatusBanner tone="warning" message={tFree("questions.year", { count: question.rows ?? 0 })} />
            <div className="event-free-import-question-actions">
              {(question.options ?? []).map((year) => (
                <button key={year} type="button" className="button-secondary" disabled={loading} onClick={() => onAnswer({ ...answers, year })}>
                  {year}
                </button>
              ))}
            </div>
          </div>
        ) : null,
      )}

      {analysis.series.map((series) => {
        const draft = drafts[series.id] ?? { start: series.start ?? "", end: series.end ?? "" };
        return (
          <div key={series.id} className="event-free-import-series" role="group" aria-label={tFree("series.title")}>
            <div className="event-free-import-series-head">
              <Badge variant={series.problem ? "warning" : "info"}>{tFree("series.badge")}</Badge>
              <span>{series.label}</span>
              {series.problem ? null : <span className="muted">{tFree("series.count", { count: series.count })}</span>}
            </div>
            {series.problem ? (
              <>
                <StatusBanner tone="warning" message={tFree(`series.problem.${series.problem}`, { max: 60 })} />
                <div className="event-free-import-series-fields">
                  <label className="field-stack">
                    <span className="field-label">{tFree("series.start")}</span>
                    <DateInput value={draft.start} onChange={(value) => setDrafts((current) => ({ ...current, [series.id]: { ...draft, start: value } }))} />
                  </label>
                  <label className="field-stack">
                    <span className="field-label">{tFree("series.end")}</span>
                    <DateInput value={draft.end} onChange={(value) => setDrafts((current) => ({ ...current, [series.id]: { ...draft, end: value } }))} />
                  </label>
                  <button
                    type="button"
                    className="button-secondary"
                    disabled={!draft.start || !draft.end || loading}
                    onClick={() => onAnswer({ ...answers, series: { ...answers.series, [series.id]: { start: draft.start, end: draft.end } } })}
                  >
                    {tFree("series.apply")}
                  </button>
                </div>
              </>
            ) : null}
          </div>
        );
      })}

      <div className="status-row" aria-live="polite">
        {analysis.year !== null ? (
          <label className="event-free-import-year">
            <span>{tFree(`year.${analysis.year_source ?? "next"}`, { year: analysis.year })}</span>
            <Select aria-label={tFree("year.change")} value={String(analysis.year)} disabled={loading} onChange={(event) => onAnswer({ ...answers, year: Number(event.target.value) })}>
              {yearOptions.map((year) => (
                <option key={year} value={year}>{year}</option>
              ))}
            </Select>
          </label>
        ) : null}
        {preview.duplicate_count ? <Badge variant="neutral">{t("importModal.withDuplicates", { count: preview.duplicate_count })}</Badge> : null}
        {loading ? <span className="muted">{tCommon("tabularImport.updatingPreview")}</span> : null}
      </div>
    </>
  );
}

function seriesGroups(analysis: EventFreeImportAnalysis) {
  const byId = new Map(analysis.series.map((series) => [series.id, series]));
  const rows = new Map<string, Row[]>();
  for (const row of analysis.preview.rows) {
    if (row.series_id) rows.set(row.series_id, [...(rows.get(row.series_id) ?? []), row]);
  }
  return { byId, rows };
}

function rowTime(row: Row): string {
  return [row.start_time, row.end_time].filter(Boolean).join("–");
}

export function EventImportPreviewTable({ analysis, selection, className }: { analysis: EventFreeImportAnalysis; selection: Selection; className?: string }) {
  const t = useTranslations("eventImport");
  const tFree = useTranslations("eventImport.freeImport");
  const { byId, rows: bySeries } = seriesGroups(analysis);
  const rows = analysis.preview.rows;
  return (
    <DataTable
      className={className}
      columns={[
        t("importModal.previewColumns.select"), t("importModal.previewColumns.startDate"), t("importModal.previewColumns.time"),
        t("importModal.previewColumns.title"), t("importModal.previewColumns.location"), t("importModal.previewColumns.tag"),
        t("importModal.previewColumns.status"),
      ]}
      emptyMessage={tFree("empty")}
    >
      {rows.map((row, index) => {
        const series = row.series_id ? byId.get(row.series_id) : undefined;
        const firstOfSeries = Boolean(series) && rows.findIndex((other) => other.series_id === row.series_id) === index;
        const seriesRows = row.series_id ? bySeries.get(row.series_id) ?? [] : [];
        const allSelected = seriesRows.every((other) => selection.isSelected(other));
        return (
          <Fragment key={row.row_number}>
            {firstOfSeries && series ? (
              <tr className="event-free-import-series-row">
                <td>
                  <input type="checkbox" checked={allSelected} onChange={() => selection.setRows(seriesRows, !allSelected)} aria-label={tFree("series.selectAll", { label: series.label })} />
                </td>
                <td colSpan={6}>
                  <strong>{tFree("series.badge")}</strong> {series.label} <span className="muted">· {tFree("series.count", { count: seriesRows.length })}</span>
                </td>
              </tr>
            ) : null}
            <tr className={row.error ? "table-row-error" : selection.isSelected(row) ? undefined : "table-row-skipped"} title={row.raw ?? undefined}>
              <td>
                <input
                  type="checkbox"
                  checked={selection.isSelected(row)}
                  disabled={Boolean(row.error)}
                  onChange={() => selection.toggleRow(row)}
                  aria-label={tFree("selectRow", { row: row.source_row ?? row.row_number, title: row.title ?? "" })}
                />
              </td>
              <td>
                {row.event_date ? formatDate(row.event_date) : <span className="muted">–</span>}
                {row.event_end_date ? ` – ${formatDate(row.event_end_date)}` : null}
              </td>
              <td>{rowTime(row) || <span className="muted">{tFree("allDay")}</span>}</td>
              <td>{row.title ?? <span className="muted">–</span>}</td>
              <td>
                {row.location ?? <span className="muted">–</span>}
                {row.location_suggestion ? <small className="muted event-import-suggestion">{t("importModal.locationSuggestion", { location: row.location_suggestion })}</small> : null}
              </td>
              <td>{row.tag ? <span className="pill">{row.tag}</span> : <span className="muted">–</span>}</td>
              <td><RowStatusBadges row={row} /></td>
            </tr>
          </Fragment>
        );
      })}
    </DataTable>
  );
}

/** Karten statt Tabelle (Brief 108): Datum gross, Zeit, Titel, Ort, Status, Kästchen; Wiederholungen beisammen. */
export function EventImportCards({ analysis, selection, className }: { analysis: EventFreeImportAnalysis; selection: Selection; className?: string }) {
  const t = useTranslations("eventImport");
  const tFree = useTranslations("eventImport.freeImport");
  const { byId, rows: bySeries } = seriesGroups(analysis);
  const rows = analysis.preview.rows;
  if (rows.length === 0) return <p className={`muted ${className ?? ""}`}>{tFree("empty")}</p>;
  return (
    <ul className={`event-import-cards ${className ?? ""}`} aria-label={tFree("cardsLabel")}>
      {rows.map((row, index) => {
        const series = row.series_id ? byId.get(row.series_id) : undefined;
        const firstOfSeries = Boolean(series) && rows.findIndex((other) => other.series_id === row.series_id) === index;
        const seriesRows = row.series_id ? bySeries.get(row.series_id) ?? [] : [];
        const allSelected = seriesRows.every((other) => selection.isSelected(other));
        const selected = selection.isSelected(row);
        return (
          <Fragment key={row.row_number}>
            {firstOfSeries && series ? (
              <li className="event-import-card-group">
                <label className="checkbox-row">
                  <input type="checkbox" checked={allSelected} onChange={() => selection.setRows(seriesRows, !allSelected)} aria-label={tFree("series.selectAll", { label: series.label })} />
                  <span><strong>{tFree("series.badge")}</strong> · {tFree("series.count", { count: seriesRows.length })}</span>
                </label>
                <span className="muted event-import-card-raw">{series.label}</span>
              </li>
            ) : null}
            <li className={`event-import-card${selected ? "" : " event-import-card-skipped"}${row.error ? " event-import-card-error" : ""}${row.series_id ? " event-import-card-series" : ""}`}>
              <input
                type="checkbox"
                className="event-import-card-check"
                checked={selected}
                disabled={Boolean(row.error)}
                onChange={() => selection.toggleRow(row)}
                aria-label={tFree("selectRow", { row: row.source_row ?? row.row_number, title: row.title ?? "" })}
              />
              <div className="event-import-card-body">
                <strong className="event-import-card-date">
                  {row.event_date ? formatWeekdayDate(row.event_date) : tFree("noDate")}
                  {row.event_end_date ? ` – ${formatDate(row.event_end_date)}` : null}
                </strong>
                <span className="muted">{rowTime(row) || tFree("allDay")}</span>
                <span className="event-import-card-title">{row.title ?? "–"}</span>
                {row.location ? <span className="muted">{row.location}</span> : null}
                {row.location_suggestion ? <small className="muted">{t("importModal.locationSuggestion", { location: row.location_suggestion })}</small> : null}
                {row.tag ? <span className="pill">{row.tag}</span> : null}
                {row.evidence_line ? <small className="muted event-import-card-raw">{tFree("evidence", { line: row.evidence_line, text: row.raw ?? "" })}</small> : null}
                <RowStatusBadges row={row} />
              </div>
            </li>
          </Fragment>
        );
      })}
    </ul>
  );
}
