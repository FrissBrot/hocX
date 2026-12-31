"use client";

import "@/app/styles/event-import.css";
import { useState } from "react";
import { useTranslations } from "next-intl";

import type { useEventImportSelection } from "@/components/events/use-event-import-selection";
import { Badge } from "@/components/ui/badge";
import { DateInput } from "@/components/ui/date-input";
import { StatusBanner } from "@/components/ui/status-banner";
import { formatDate, formatWeekdayDate } from "@/lib/utils/format";
import type { EventFreeImportAnalysis, EventFreeImportAnswers } from "@/types/api";

/**
 * Bausteine der Vorschau eines Terminvorschlags aus einer freien Liste (1.19 I2–I4), gemeinsam für den
 * Dialog «Termine aus einer Liste übernehmen» und das Assistent-Dock:
 * - `ProposalNotices`: was gelesen wurde, Rückfrage zum Jahr und woher das Jahr kommt («Jahr ändern»).
 * - `EventImportCards`: Karten auf allen Breiten (Design 1.19 Nr. 122: jede Zeile hat eigene Rückfragen),
 *   Wiederholungen als eine Karte mit Ab/Bis und «… Termine zeigen».
 * Zahlen und Status kommen vom Server; hier wird nur gezeigt und gewählt.
 */
type Selection = ReturnType<typeof useEventImportSelection>;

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

const INFO_NOTES = new Set(["overnight"]);

export function RowStatusBadges({ row, showValid = true }: { row: Row; showValid?: boolean }) {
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
        <Badge key={note.code} variant={INFO_NOTES.has(note.code) ? "info" : "warning"}>{tFree(`notes.${note.code}`, note.params)}</Badge>
      ))}
      {showValid && !row.error && row.status !== "duplicate" && !(row.notes ?? []).length ? <Badge variant="success">{t("importModal.rowValid")}</Badge> : null}
      {row.tag_new && !row.error ? <Badge variant="warning">{t("importModal.tagNew")}</Badge> : null}
    </div>
  );
}

export function ProposalNotices({
  analysis,
  answers,
  loading,
  onAnswer,
  onRetake,
}: {
  analysis: EventFreeImportAnalysis;
  answers: EventFreeImportAnswers;
  loading: boolean;
  onAnswer: (next: EventFreeImportAnswers) => void;
  /** «Neues Foto» bei wenig gelesenem Text (nur im Dialog) */
  onRetake?: () => void;
}) {
  const t = useTranslations("eventImport");
  const tFree = useTranslations("eventImport.freeImport");
  const tCommon = useTranslations("common");
  const [changingYear, setChangingYear] = useState(false);
  const preview = analysis.preview;
  const yearQuestion = analysis.questions.find((question) => question.kind === "year");
  const yearOptions = analysis.year === null ? [] : [analysis.year - 1, analysis.year, analysis.year + 1];
  const chooseYear = (year: number) => {
    setChangingYear(false);
    onAnswer({ ...answers, year });
  };
  return (
    <>
      {analysis.reading?.few_words ? (
        <div className="event-free-import-question">
          <StatusBanner tone="warning" message={tFree("reading.fewWords", { count: analysis.reading.words })} />
          {onRetake ? (
            <div className="event-free-import-question-actions">
              <button type="button" className="button-secondary" onClick={onRetake}>{tFree("reading.retake")}</button>
            </div>
          ) : null}
        </div>
      ) : null}
      {analysis.reading && !analysis.reading.few_words ? <StatusBanner tone="info" message={tFree("reading.checkHint")} /> : null}

      {yearQuestion ? (
        <div className="event-free-import-question" role="group" aria-label={tFree("questions.yearTitle")}>
          <StatusBanner tone="warning" message={tFree("questions.year", { count: yearQuestion.rows ?? 0 })} />
          <div className="event-free-import-question-actions">
            {(yearQuestion.options ?? []).map((year) => (
              <button key={year} type="button" className="button-secondary" disabled={loading} onClick={() => chooseYear(year)}>
                {year}
              </button>
            ))}
          </div>
        </div>
      ) : null}

      <div className="status-row" aria-live="polite">
        {analysis.year !== null ? (
          <div className="event-free-import-year" role="group" aria-label={tFree("year.change")}>
            <span>{tFree(`year.${analysis.year_source ?? "answer"}`, { year: analysis.year })}</span>
            {changingYear ? (
              yearOptions.map((year) => (
                <button
                  key={year}
                  type="button"
                  className={year === analysis.year ? "button-toggle button-toggle-active" : "button-toggle"}
                  aria-pressed={year === analysis.year}
                  disabled={loading}
                  onClick={() => chooseYear(year)}
                >
                  {year}
                </button>
              ))
            ) : (
              <button type="button" className="button-secondary button-ghost" disabled={loading} onClick={() => setChangingYear(true)}>
                {tFree("year.change")}
              </button>
            )}
          </div>
        ) : null}
        {preview.duplicate_count ? <Badge variant="neutral">{t("importModal.withDuplicates", { count: preview.duplicate_count })}</Badge> : null}
        {loading ? <span className="muted">{tCommon("tabularImport.updatingPreview")}</span> : null}
      </div>
    </>
  );
}

/** Ab/Bis einer Wiederholung: vorbelegt; bei fehlendem Ende fragt hocX (rät nicht). Neu erzeugt wird mit «Termine erzeugen». */
function SeriesFields({
  series,
  answers,
  loading,
  onAnswer,
}: {
  series: EventFreeImportAnalysis["series"][number];
  answers: EventFreeImportAnswers;
  loading: boolean;
  onAnswer: (next: EventFreeImportAnswers) => void;
}) {
  const tFree = useTranslations("eventImport.freeImport");
  const [draft, setDraft] = useState({ start: series.start ?? "", end: series.end ?? "" });
  const changed = draft.start !== (series.start ?? "") || draft.end !== (series.end ?? "");
  return (
    <>
      <div className="event-free-import-series-fields">
        <label className="field-stack">
          <span className="field-label">{tFree("series.start")}</span>
          <DateInput value={draft.start} onChange={(value) => setDraft((current) => ({ ...current, start: value }))} />
        </label>
        <label className="field-stack">
          <span className="field-label">{tFree("series.end")}</span>
          <DateInput value={draft.end} onChange={(value) => setDraft((current) => ({ ...current, end: value }))} />
        </label>
        {series.problem || changed ? (
          <button
            type="button"
            className="button-secondary"
            disabled={!draft.start || !draft.end || loading}
            onClick={() => onAnswer({ ...answers, series: { ...answers.series, [series.id]: { start: draft.start, end: draft.end } } })}
          >
            {tFree("series.apply")}
          </button>
        ) : null}
      </div>
      {series.problem ? <StatusBanner tone="warning" message={tFree(`series.problem.${series.problem}`, { max: 60 })} /> : null}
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

/** Karten (Brief 108, Design 1.19 Nr. 122): Titel, Datum · Zeit · Ort, Hinweise, Kästchen; unsichere Zeilen
 * gelb und abgewählt. Eine Wiederholung ist eine Karte mit Ab/Bis; ihre Termine zeigt «… Termine zeigen». */
export function EventImportCards({
  analysis,
  selection,
  className,
  answers,
  loading = false,
  onAnswer,
}: {
  analysis: EventFreeImportAnalysis;
  selection: Selection;
  className?: string;
  answers?: EventFreeImportAnswers;
  loading?: boolean;
  onAnswer?: (next: EventFreeImportAnswers) => void;
}) {
  const t = useTranslations("eventImport");
  const tFree = useTranslations("eventImport.freeImport");
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const { byId, rows: bySeries } = seriesGroups(analysis);
  const rows = analysis.preview.rows;
  const withoutRows = analysis.series.filter((series) => !bySeries.has(series.id));
  if (rows.length === 0 && withoutRows.length === 0) return <p className={`muted ${className ?? ""}`}>{tFree("empty")}</p>;

  function seriesCard(series: EventFreeImportAnalysis["series"][number], seriesRows: Row[]) {
    const allSelected = seriesRows.length > 0 && seriesRows.every((other) => selection.isSelected(other));
    const open = expanded.has(series.id);
    const listId = `event-import-series-${series.id}`;
    return (
      <li key={`series-${series.id}`} className={`event-import-card event-import-card-group${series.problem ? " event-import-card-uncertain" : ""}`}>
        <input
          type="checkbox"
          className="event-import-card-check"
          checked={allSelected}
          disabled={seriesRows.length === 0}
          onChange={() => selection.setRows(seriesRows, !allSelected)}
          aria-label={tFree("series.selectAll", { label: series.label })}
        />
        <div className="event-import-card-body">
          <strong className="event-import-card-title">{series.label}</strong>
          <span className="muted">
            {series.problem ? tFree("series.endOpen") : tFree("series.count", { count: seriesRows.length })}
          </span>
          <span className="event-import-card-badges"><Badge variant="info">{tFree("series.badge")}</Badge></span>
          {answers && onAnswer ? <SeriesFields key={`${series.start}-${series.end}`} series={series} answers={answers} loading={loading} onAnswer={onAnswer} /> : null}
          {seriesRows.length > 0 ? (
            <>
              <span className="muted">{tFree("series.allIncluded")}</span>
              <span>
                <button type="button" className="button-secondary button-ghost" aria-expanded={open} aria-controls={listId} onClick={() => setExpanded((current) => {
                  const next = new Set(current);
                  if (next.has(series.id)) next.delete(series.id);
                  else next.add(series.id);
                  return next;
                })}>
                  {open ? tFree("series.hide") : tFree("series.show", { count: seriesRows.length })}
                </button>
              </span>
              {open ? (
                <ul id={listId} className="event-import-cards event-import-series-list">
                  {seriesRows.map((row) => rowCard(row))}
                </ul>
              ) : null}
            </>
          ) : null}
        </div>
      </li>
    );
  }

  function rowCard(row: Row) {
    const selected = selection.isSelected(row);
    const uncertain = !row.error && (row.notes ?? []).some((note) => !INFO_NOTES.has(note.code));
    const when = row.event_date ? (
      <>
        {formatWeekdayDate(row.event_date)}
        {row.event_end_date ? ` – ${formatDate(row.event_end_date)}` : null}
      </>
    ) : tFree("noDate");
    return (
      <li
        key={row.row_number}
        className={`event-import-card${selected ? "" : " event-import-card-skipped"}${row.error ? " event-import-card-error" : ""}${uncertain ? " event-import-card-uncertain" : ""}`}
      >
        <input
          type="checkbox"
          className="event-import-card-check"
          checked={selected}
          disabled={Boolean(row.error)}
          onChange={() => selection.toggleRow(row)}
          aria-label={tFree("selectRow", { row: row.source_row ?? row.row_number, title: row.title ?? "" })}
        />
        <div className="event-import-card-body">
          <strong className="event-import-card-title">{row.title ?? "–"}</strong>
          <span className="muted num">
            {when} · {rowTime(row) || tFree("allDay")}
            {row.location ? ` · ${row.location}` : null}
          </span>
          {row.location_suggestion ? <small className="muted">{t("importModal.locationSuggestion", { location: row.location_suggestion })}</small> : null}
          {row.tag ? <span><span className="pill">{row.tag}</span></span> : null}
          {row.evidence_line ? <small className="muted event-import-card-raw">{tFree("evidence", { line: row.evidence_line, text: row.raw ?? "" })}</small> : null}
          <RowStatusBadges row={row} showValid={false} />
        </div>
      </li>
    );
  }

  return (
    <ul className={`event-import-cards ${className ?? ""}`} aria-label={tFree("cardsLabel")}>
      {rows.map((row, index) => {
        if (!row.series_id) return rowCard(row);
        const series = byId.get(row.series_id);
        const firstOfSeries = rows.findIndex((other) => other.series_id === row.series_id) === index;
        if (!series) return rowCard(row);
        return firstOfSeries ? seriesCard(series, bySeries.get(row.series_id) ?? []) : null;
      })}
      {withoutRows.map((series) => seriesCard(series, []))}
    </ul>
  );
}
