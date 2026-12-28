"use client";

import { ChangeEvent, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { EventImportCards, EventImportPreviewTable, ProposalNotices, useNarrowView } from "@/components/events/event-import-proposal";
import { useEventImportSelection } from "@/components/events/use-event-import-selection";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { Tabs } from "@/components/ui/tabs";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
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
  initialFile = null,
}: {
  open: boolean;
  onClose: () => void;
  onImported: (result: EventImportResult) => void;
  onUndo?: (batchId: string) => void;
  /** 1.20 (T3): Tabelle aus «Dateien», die hocX als Terminliste erkannt hat - Deutung startet beim Öffnen. */
  initialFile?: File | null;
}) {
  const t = useTranslations("events");
  const tImp = useTranslations("eventImport");
  const tFree = useTranslations("eventImport.freeImport");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const confirm = useConfirm();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [mode, setMode] = useState<"text" | "file">("text");
  const [text, setText] = useState("");
  const [input, setInput] = useState<Input | null>(null);
  const [answers, setAnswers] = useState<EventFreeImportAnswers>({ year: null, series: {} });
  const [analysis, setAnalysis] = useState<EventFreeImportAnalysis | null>(null);
  const [loading, setLoading] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const selection = useEventImportSelection();
  const narrow = useNarrowView();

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

  useEffect(() => {
    if (!open || !initialFile) return;
    setMode("file");
    void analyze({ kind: "file", file: initialFile }, { year: null, series: {} });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- nur beim Öffnen mit der übergebenen Datei
  }, [open, initialFile]);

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
      const ok = await confirm({ title: tImp("importModal.confirm.title"), message: parts.join(" · "), confirmLabel: tImp("importModal.confirm.action") });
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
      showToast(message, result.created_count > 0 ? "success" : "info", batchId && onUndo ? { action: { label: tImp("importBatches.undo"), onClick: () => onUndo(batchId) } } : undefined);
      onImported(result);
    } catch (caught) {
      showToast(apiErrorMessage(caught, tCommon, "csvImportErrors", t("toasts.csvImportFailed")), "error");
    } finally {
      setCommitting(false);
    }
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
              <button type="button" className="button-secondary button-ghost" onClick={() => setAnalysis(null)}>
                {tFree("otherInput")}
              </button>
            </div>

            <ProposalNotices analysis={analysis} answers={answers} loading={loading} onAnswer={(next) => input && void analyze(input, next)} />

            {selection.decisionsPanel(preview)}

            {narrow ? (
              <EventImportCards analysis={analysis} selection={selection} />
            ) : (
              <EventImportPreviewTable analysis={analysis} selection={selection} />
            )}
          </>
        ) : null}

        <div className="modal-actions">
          {preview && counts ? (
            <span className="muted tabular-import-footer-note" aria-live="polite">
              {tImp("importModal.selectionSummary", { selected: counts.selected.length, total: preview.rows.length, skipped: counts.skipped })}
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
              {committing ? tCommon("tabularImport.importing") : tImp("importModal.importRows", { count: counts.selected.length })}
            </button>
          ) : null}
        </div>
      </div>
    </Modal>
  );
}
