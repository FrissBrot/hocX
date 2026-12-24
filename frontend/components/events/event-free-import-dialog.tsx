"use client";

import { ChangeEvent, Fragment, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { useEventImportSelection } from "@/components/events/use-event-import-selection";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { Tabs } from "@/components/ui/tabs";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatDate } from "@/lib/utils/format";
import type { EventFreeImportAnalysis, EventFreeImportAnswers, EventImportResult } from "@/types/api";

/**
 * Termine aus einer beliebigen Liste übernehmen (1.19 I2): eingefügter Text (WhatsApp, Mail, Excel-Ausschnitt)
 * oder eine Excel-/CSV-Datei ohne hocX-Vorlage. hocX deutet lokal (ohne KI) Datum, Uhrzeit, Ort und
 * Wiederholungen, zeigt Annahmen und Rückfragen (Jahr, Ende einer Wiederholung) und prüft die Zeilen wie der
 * Datei-Import (Dubletten, neue Tags). Angelegt wird erst mit «… Termine übernehmen», über die Zeilen-Route
 * des Termin-Imports (Stapel, Rückgängig 30 Tage). Datei und Text bleiben im Browser.
 */
const ACCEPT =
  ".csv,.xlsx,.txt,.pdf,.jpg,.jpeg,.png,.webp,.heic,.heif,text/csv,text/plain,application/pdf,image/jpeg,image/png,image/webp,image/heic,image/heif," +
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

/** Foto oder PDF (1.19 I3): lokale Texterkennung; Excel/CSV/Text: Tabellen-Deutung. Nur die Wahl der
 * Route; geprüft wird im Backend nach Magic-Bytes. */
export function isImageOrPdf(file: File): boolean {
  return /^image\//.test(file.type) || file.type === "application/pdf" || /\.(pdf|jpe?g|png|webp|heic|heif)$/i.test(file.name);
}
const MAX_TEXT = 50_000;

type Input = { kind: "text"; text: string } | { kind: "file"; file: File };

export function EventFreeImportDialog({
  open,
  onClose,
  onImported,
  onUndo,
}: {
  open: boolean;
  onClose: () => void;
  onImported: (result: EventImportResult) => void;
  onUndo?: (batchId: string) => void;
}) {
  const t = useTranslations("events");
  const tFree = useTranslations("events.freeImport");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const confirm = useConfirm();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [mode, setMode] = useState<"text" | "file">("text");
  const [text, setText] = useState("");
  const [input, setInput] = useState<Input | null>(null);
  const [answers, setAnswers] = useState<EventFreeImportAnswers>({ year: null, series: {} });
  const [seriesDrafts, setSeriesDrafts] = useState<Record<string, { start: string; end: string }>>({});
  const [analysis, setAnalysis] = useState<EventFreeImportAnalysis | null>(null);
  const [loading, setLoading] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const selection = useEventImportSelection();

  async function analyze(next: Input, nextAnswers: EventFreeImportAnswers) {
    setLoading(true);
    setError(null);
    try {
      let result: EventFreeImportAnalysis;
      if (next.kind === "text") {
        result = await browserApiFetch<EventFreeImportAnalysis>("/api/events/import-free/analyze-text", {
          method: "POST",
          body: JSON.stringify({ text: next.text, answers: nextAnswers }),
          headers: { "Content-Type": "application/json" },
        });
      } else {
        const body = new FormData();
        body.append("file", next.file);
        body.append("answers", JSON.stringify(nextAnswers));
        const route = isImageOrPdf(next.file) ? "/api/events/import-free/analyze-image" : "/api/events/import-free/analyze-file";
        result = await browserApiFetch<EventFreeImportAnalysis>(route, { method: "POST", body, timeoutMs: LONG_RUNNING_TIMEOUT_MS });
      }
      setInput(next);
      setAnswers(nextAnswers);
      setAnalysis(result);
      selection.reset(result.preview);
    } catch (caught) {
      setError(apiErrorMessage(caught, tCommon, "csvImportErrors", tFree("analyzeFailed")));
    } finally {
      setLoading(false);
    }
  }

  function handleFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) void analyze({ kind: "file", file }, { year: null, series: {} });
  }

  async function runImport() {
    if (!analysis) return;
    const preview = analysis.preview;
    const parts = selection.confirmParts(preview);
    if (parts) {
      const ok = await confirm({ title: t("importModal.confirm.title"), message: parts.join(" · "), confirmLabel: t("importModal.confirm.action") });
      if (!ok) return;
    }
    setCommitting(true);
    try {
      const result = await browserApiFetch<EventImportResult>("/api/events/import-rows", {
        method: "POST",
        body: JSON.stringify({
          headers: analysis.headers,
          rows: analysis.rows,
          column_map: analysis.column_map,
          options: selection.options(preview),
          source: input?.kind === "file" ? (isImageOrPdf(input.file) ? "image" : "file") : "text",
        }),
        headers: { "Content-Type": "application/json" },
        timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      const batchId = result.batch_id;
      const message = result.skipped_duplicate_rows.length > 0
        ? t("toasts.importedPartly", { count: result.created_count, duplicates: result.skipped_duplicate_rows.length })
        : t("toasts.importedCount", { count: result.created_count });
      showToast(message, result.created_count > 0 ? "success" : "info", batchId && onUndo ? { action: { label: t("importBatches.undo"), onClick: () => onUndo(batchId) } } : undefined);
      onImported(result);
    } catch (caught) {
      showToast(apiErrorMessage(caught, tCommon, "csvImportErrors", t("toasts.csvImportFailed")), "error");
    } finally {
      setCommitting(false);
    }
  }

  function csvRowError(row: EventFreeImportAnalysis["preview"]["rows"][number]): string {
    if (row.error_code && t.has(`csvErrors.${row.error_code}`)) {
      // Zeile der Quelle (Text/Datei), nicht der Ergebnistabelle
      const params = { ...(row.error_params ?? {}), row: row.source_row ?? row.error_params?.row ?? row.row_number };
      return t(`csvErrors.${row.error_code}`, params as Record<string, string | number>);
    }
    return row.error ?? "";
  }

  const inputTabs = [
    {
      id: "text",
      label: tFree("tabs.text"),
      content: (
        <div className="grid event-free-import-input">
          <label className="field-stack">
            <span className="field-label">{tFree("textLabel")}</span>
            <textarea
              className="event-free-import-text"
              value={text}
              rows={8}
              maxLength={MAX_TEXT}
              placeholder={tFree("textPlaceholder")}
              onChange={(event) => setText(event.target.value)}
            />
            <span className="field-help">{tFree("textHelp")}</span>
          </label>
          <div className="event-free-import-actions">
            <button type="button" className="button-secondary" disabled={loading || !text.trim()} onClick={() => void analyze({ kind: "text", text }, { year: null, series: {} })}>
              {loading ? tFree("analyzing") : tFree("analyze")}
            </button>
          </div>
        </div>
      ),
    },
    {
      id: "file",
      label: tFree("tabs.file"),
      content: (
        <div className="csv-import-dropzone event-free-import-input">
          <strong>{tFree("fileTitle")}</strong>
          <span className="muted">{tFree("fileHelp")}</span>
          <button type="button" className="button-secondary" disabled={loading} onClick={() => inputRef.current?.click()}>
            {loading ? tFree("analyzing") : tCommon("tabularImport.chooseFile")}
          </button>
        </div>
      ),
    },
  ];

  const preview = analysis?.preview ?? null;
  const counts = preview ? selection.selection(preview) : null;
  const seriesById = new Map((analysis?.series ?? []).map((series) => [series.id, series]));
  const rowsBySeries = new Map<string, NonNullable<typeof preview>["rows"]>();
  for (const row of preview?.rows ?? []) {
    if (!row.series_id) continue;
    rowsBySeries.set(row.series_id, [...(rowsBySeries.get(row.series_id) ?? []), row]);
  }

  function yearAssumption() {
    if (!analysis || analysis.year === null) return null;
    const options = [analysis.year - 1, analysis.year, analysis.year + 1];
    return (
      <label className="event-free-import-year">
        <span>{tFree(`year.${analysis.year_source ?? "next"}`, { year: analysis.year })}</span>
        <Select
          aria-label={tFree("year.change")}
          value={String(analysis.year)}
          onChange={(event) => input && void analyze(input, { ...answers, year: Number(event.target.value) })}
        >
          {options.map((year) => (
            <option key={year} value={year}>{year}</option>
          ))}
        </Select>
      </label>
    );
  }

  return (
    <Modal open={open} onClose={onClose} title={tFree("title")} description={tFree("description")} size="wide">
      <div className="grid tabular-import">
        <input ref={inputRef} type="file" accept={ACCEPT} onChange={handleFile} hidden tabIndex={-1} aria-hidden="true" data-testid="free-import-file" />
        <p className="muted">{tFree("localNote")}</p>
        {!analysis ? <Tabs tabs={inputTabs} activeId={mode} onChange={(id) => setMode(id as "text" | "file")} /> : null}
        {error ? <StatusBanner tone="error" message={error} /> : null}

        {analysis && preview ? (
          <>
            <div className="csv-import-file-row">
              <span>
                <strong>{input?.kind === "file" ? input.file.name : tFree("pastedText")}</strong>
                <span className="muted"> · {tFree("recognized", { count: preview.rows.length })}</span>
                {analysis.reading ? (
                  <span className="muted">
                    {" · "}
                    {tFree(analysis.reading.cropped ? "reading.wordsCropped" : "reading.words", { count: analysis.reading.words })}
                  </span>
                ) : null}
              </span>
              <button type="button" className="button-secondary button-ghost" onClick={() => { setAnalysis(null); setSeriesDrafts({}); }}>
                {tFree("otherInput")}
              </button>
            </div>

            {analysis.reading?.few_words ? <StatusBanner tone="warning" message={tFree("reading.fewWords", { count: analysis.reading.words })} /> : null}
            {analysis.reading && !analysis.reading.few_words ? <p className="muted">{tFree("reading.checkHint")}</p> : null}

            {analysis.questions.map((question) =>
              question.kind === "year" ? (
                <div key="year" className="event-free-import-question" role="group" aria-label={tFree("questions.yearTitle")}>
                  <StatusBanner tone="warning" message={tFree("questions.year", { count: question.rows ?? 0 })} />
                  <div className="event-free-import-question-actions">
                    {(question.options ?? []).map((year) => (
                      <button key={year} type="button" className="button-secondary" onClick={() => input && void analyze(input, { ...answers, year })}>
                        {year}
                      </button>
                    ))}
                  </div>
                </div>
              ) : null,
            )}

            {analysis.series.map((series) => {
              const draft = seriesDrafts[series.id] ?? { start: series.start ?? "", end: series.end ?? "" };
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
                          <DateInput value={draft.start} onChange={(value) => setSeriesDrafts((current) => ({ ...current, [series.id]: { ...draft, start: value } }))} />
                        </label>
                        <label className="field-stack">
                          <span className="field-label">{tFree("series.end")}</span>
                          <DateInput value={draft.end} onChange={(value) => setSeriesDrafts((current) => ({ ...current, [series.id]: { ...draft, end: value } }))} />
                        </label>
                        <button
                          type="button"
                          className="button-secondary"
                          disabled={!draft.start || !draft.end || loading}
                          onClick={() => input && void analyze(input, { ...answers, series: { ...answers.series, [series.id]: { start: draft.start, end: draft.end } } })}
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
              {yearAssumption()}
              {preview.duplicate_count ? <Badge variant="neutral">{t("importModal.withDuplicates", { count: preview.duplicate_count })}</Badge> : null}
              {loading ? <span className="muted">{tCommon("tabularImport.updatingPreview")}</span> : null}
            </div>

            {selection.decisionsPanel(preview)}

            <DataTable
              columns={[
                t("importModal.previewColumns.select"), t("importModal.previewColumns.startDate"), t("importModal.previewColumns.time"),
                t("importModal.previewColumns.title"), t("importModal.previewColumns.location"), t("importModal.previewColumns.tag"),
                t("importModal.previewColumns.status"),
              ]}
              emptyMessage={tFree("empty")}
            >
              {preview.rows.map((row, index) => {
                const series = row.series_id ? seriesById.get(row.series_id) : undefined;
                const firstOfSeries = Boolean(series) && preview.rows.findIndex((other) => other.series_id === row.series_id) === index;
                const seriesRows = row.series_id ? rowsBySeries.get(row.series_id) ?? [] : [];
                const allSelected = seriesRows.every((other) => selection.isSelected(other));
                const time = [row.start_time, row.end_time].filter(Boolean).join("–");
                return (
                  <Fragment key={row.row_number}>
                    {firstOfSeries && series ? (
                      <tr className="event-free-import-series-row">
                        <td>
                          <input
                            type="checkbox"
                            checked={allSelected}
                            onChange={() => selection.setRows(seriesRows, !allSelected)}
                            aria-label={tFree("series.selectAll", { label: series.label })}
                          />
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
                      <td>{time || <span className="muted">{tFree("allDay")}</span>}</td>
                      <td>{row.title ?? <span className="muted">–</span>}</td>
                      <td>
                        {row.location ?? <span className="muted">–</span>}
                        {row.location_suggestion ? <small className="muted event-import-suggestion">{t("importModal.locationSuggestion", { location: row.location_suggestion })}</small> : null}
                      </td>
                      <td>{row.tag ? <span className="pill">{row.tag}</span> : <span className="muted">–</span>}</td>
                      <td>
                        <div className="event-import-status">
                          {row.error ? <Badge variant="danger">{csvRowError(row)}</Badge> : null}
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
                      </td>
                    </tr>
                  </Fragment>
                );
              })}
            </DataTable>
          </>
        ) : null}

        <div className="modal-actions">
          {preview && counts ? (
            <span className="muted tabular-import-footer-note" aria-live="polite">
              {t("importModal.selectionSummary", { selected: counts.selected.length, total: preview.rows.length, skipped: counts.skipped })}
            </span>
          ) : null}
          <button type="button" className="button-ghost" onClick={onClose}>
            {tCommon("tabularImport.cancel")}
          </button>
          {preview && counts ? (
            <button
              type="button"
              className="button-primary"
              disabled={committing || loading || counts.selected.length === 0 || counts.missingDecision}
              onClick={() => void runImport()}
            >
              {committing ? tCommon("tabularImport.importing") : t("importModal.importRows", { count: counts.selected.length })}
            </button>
          ) : null}
        </div>
      </div>
    </Modal>
  );
}
