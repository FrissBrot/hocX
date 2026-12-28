"use client";

import { ChangeEvent, ReactNode, useEffect, useRef } from "react";
import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { EventImportCards, ProposalNotices } from "@/components/events/event-import-proposal";
import { useEventImportSelection } from "@/components/events/use-event-import-selection";
import { MEMBER_FILE_PATTERN } from "@/components/assistant/member-import";
import { ActionIcon } from "@/components/ui/action-icons";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { useConfirm } from "@/contexts/confirm-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { apiErrorCode, apiErrorMessage } from "@/lib/api/error-message";
import { formatDate, formatWeekdayDate } from "@/lib/utils/format";
import type {
  EventFreeImportAiReplay, EventFreeImportAnalysis, EventFreeImportAnswers, EventImportResult, EventImportUndoPreview, EventImportUndoResult,
} from "@/types/api";

/**
 * Importe über den Assistenten (1.19 I4, Konzept-Briefe 103–108). Der Assistent schreibt nie und fragt kein
 * Modell: Datei, Foto oder eingefügter Text werden in hocX gedeutet (Routen `/assistant/import/*`, lokal,
 * ohne Kontingent), das Dock zeigt den Vorschlag und eine Vorschau; «Übernehmen» ist ein normaler Aufruf der
 * Person an `POST /events/import-rows` mit ihrem Recht «Termine bearbeiten» (Stapel, Audit, Rückgängig).
 * Nichts davon wird im Verlauf gespeichert.
 *
 * KI-Deutung (1.19 I5): Lässt die lokale Deutung etwas offen und hat die Organisation «Bei Bedarf mit KI deuten»
 * eingeschaltet, bietet die Vorschlagskarte «Mit KI deuten» an - mit dem Satz, was hinausgeht (E5, einmal je Datei).
 * Erst der Klick schickt die Datei erneut mit `ai`/`ai_ack`; an den Anbieter gehen nur Spaltenprofil bzw.
 * pseudonymisierter Text, nie das Bild. Antworten auf Rückfragen senden das Ergebnis (`ai_replay`) mit, ohne neuen Aufruf.
 */
export type ImportInput = { kind: "file"; file: File } | { kind: "text"; text: string };

export type ImportItem =
  | {
    kind: "proposal"; input: ImportInput; analysis: EventFreeImportAnalysis; answers: EventFreeImportAnswers; discarded?: boolean; used?: boolean;
    /** 1.19 I5: Ergebnis der KI-Deutung dieser Datei (für Rückfragen ohne neuen Aufruf). */
    aiReplay?: EventFreeImportAiReplay | null;
  }
  | { kind: "result"; result: EventImportResult; undone?: EventImportUndoResult };

const ACCEPT =
  ".csv,.xlsx,.txt,.pdf,.jpg,.jpeg,.png,.webp,.heic,.heif,text/csv,text/plain,application/pdf,image/jpeg,image/png,image/webp,image/heic,image/heif," +
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
export const EMPTY_ANSWERS: EventFreeImportAnswers = { year: null, series: {} };

export type ImportAiOptions = { run?: boolean; replay?: EventFreeImportAiReplay | null };

/** Vorschlag erstellen: Datei über `analyze-file` (Tabelle oder Foto/PDF entscheidet der Server), Text über `analyze-text`.
 * `ai.run`: die Person hat «Mit KI deuten» für diese Datei bestätigt; `ai.replay`: frühere KI-Deutung wiederverwenden. */
export async function analyzeImport(input: ImportInput, answers: EventFreeImportAnswers, ai: ImportAiOptions = {}): Promise<EventFreeImportAnalysis> {
  if (input.kind === "text") {
    return browserApiFetch<EventFreeImportAnalysis>("/api/assistant/import/analyze-text", {
      method: "POST",
      body: JSON.stringify({ text: input.text, answers, ...(ai.run ? { ai: true, ai_ack: true } : {}), ...(ai.replay ? { ai_replay: ai.replay } : {}) }),
      headers: { "Content-Type": "application/json" },
      timeoutMs: LONG_RUNNING_TIMEOUT_MS,
    });
  }
  const body = new FormData();
  body.append("file", input.file);
  body.append("answers", JSON.stringify(answers));
  if (ai.run) {
    body.append("ai", "true");
    body.append("ai_ack", "true");
  }
  if (ai.replay) body.append("ai_replay", JSON.stringify(ai.replay));
  return browserApiFetch<EventFreeImportAnalysis>("/api/assistant/import/analyze-file", { method: "POST", body, timeoutMs: LONG_RUNNING_TIMEOUT_MS });
}

/** Übersetzte Fehlermeldung einer Deutung oder eines Imports (Codes des Termin-Imports). */
export function useImportError() {
  const t = useTranslations("assistant.import");
  const tCommon = useTranslations("common");
  return (error: unknown): string => {
    if (apiErrorCode(error) === "assistant_import_unavailable") return t("errors.unavailable");
    return apiErrorMessage(error, tCommon, "csvImportErrors", t("errors.failed"));
  };
}

function formatSize(bytes: number): string {
  return bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

/** Anhängen (Brief 103): Büroklammer mit «Datei oder Foto» und «Text als Terminliste»; Ablage und Einfügen macht das Dock. */
export function ImportAttachButton({ onFile, onTextMode, disabled, allowText = true, onStored }: {
  onFile: (file: File) => void; onTextMode: () => void; disabled?: boolean;
  /** «Text als Terminliste» nur mit dem Ziel Termine (1.20: wer nur Mitglieder importieren darf, hängt nur Tabellen an). */
  allowText?: boolean;
  /** 1.20 I7: Tabelle aus «Dateien» wählen (nur mit Ziel «Listen»). */
  onStored?: () => void;
}) {
  const t = useTranslations("assistant.import");
  const inputRef = useRef<HTMLInputElement | null>(null);
  // Kamera direkt öffnen (Brief 103/108, Smartphone); am Computer öffnet es die Dateiwahl für Bilder
  const cameraRef = useRef<HTMLInputElement | null>(null);
  function handle(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) onFile(file);
  }
  return (
    <>
      <input ref={inputRef} type="file" accept={ACCEPT} onChange={handle} hidden tabIndex={-1} aria-hidden="true" data-testid="assistant-import-file" />
      <input ref={cameraRef} type="file" accept="image/*" capture="environment" onChange={handle} hidden tabIndex={-1} aria-hidden="true" />
      {disabled ? null : (
        <ActionMenu
          ariaLabel={t("attach")}
          triggerClassName="button-ghost button-icon assistant-attach"
          data-help-id="assistant.import"
          icon={
            <svg className="assistant-icon" viewBox="0 0 24 24" width={16} height={16} fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M20 11.5l-7.8 7.8a5 5 0 01-7.1-7.1l8.1-8.1a3.3 3.3 0 014.7 4.7l-8.1 8.1a1.7 1.7 0 01-2.4-2.4l7.4-7.4" />
            </svg>
          }
          items={[
            { label: t("attachFile"), onClick: () => inputRef.current?.click() },
            ...(allowText ? [
              { label: t("takePhoto"), onClick: () => cameraRef.current?.click() },
              { label: t("attachText"), onClick: onTextMode },
            ] : []),
            ...(onStored ? [{ label: t("attachStored"), onClick: onStored }] : []),
          ]}
        />
      )}
    </>
  );
}

export type ImportTarget = "events" | "lists" | "members";

/** Angehängte Datei bzw. Text-Modus über der Eingabe: Chip, Ziel (Termine, seit 1.20 Listen und Mitglieder), ruhige Zeile,
 * was geschieht. Mitglieder nur aus Tabellen (E5): bei Text oder Foto ist das Ziel gesperrt. Eine Tabelle aus «Dateien»
 * (1.20 I7) geht nur in eine Liste. */
export function ImportComposerExtras({
  input, onRemove, targets = ["events"], target = "events", onTarget,
}: {
  input: { kind: "file"; file: File } | { kind: "text" } | { kind: "stored"; id: string; name: string };
  onRemove: () => void;
  targets?: string[];
  target?: ImportTarget;
  onTarget?: (target: ImportTarget) => void;
}) {
  const t = useTranslations("assistant.import");
  const tMembers = useTranslations("memberImport");
  const membersPossible = input.kind === "file" && MEMBER_FILE_PATTERN.test(input.file.name);
  function chip(value: ImportTarget, available: boolean) {
    if (!available) {
      return <span key={value} className="assistant-chip assistant-chip-disabled" aria-disabled="true">{t(`targets.${value}`)}</span>;
    }
    const active = target === value;
    return (
      <button key={value} type="button" className={`assistant-chip${active ? " assistant-chip-active" : ""}`} aria-pressed={active} onClick={() => onTarget?.(value)}>
        {t(`targets.${value}`)}
      </button>
    );
  }
  return (
    <div className="assistant-import-extras">
      <div className="assistant-import-chip">
        <span className="assistant-import-chip-name">
          {input.kind === "file" ? input.file.name : input.kind === "stored" ? input.name : t(target === "lists" ? "textModeChipList" : "textModeChip")}
        </span>
        {input.kind === "file" ? <span className="muted assistant-small num">{formatSize(input.file.size)}</span> : null}
        <button type="button" className="button-ghost button-icon assistant-import-remove" aria-label={t("remove")} title={t("remove")} onClick={onRemove}>
          <ActionIcon name="close" width={14} height={14} />
        </button>
      </div>
      <div className="assistant-import-targets" role="group" aria-label={t("targetsLabel")}>
        {chip("events", targets.includes("events") && input.kind !== "stored")}
        {targets.includes("lists") ? chip("lists", true) : null}
        {targets.includes("members") ? chip("members", membersPossible) : null}
      </div>
      {target === "members" ? <p className="assistant-note assistant-import-local">{tMembers("dock.localNote")}</p> : (
        <p className="assistant-note assistant-import-local">{t(target === "lists" ? "localNoteList" : "localNote")}</p>
      )}
    </div>
  );
}

function counts(analysis: EventFreeImportAnalysis) {
  const rows = analysis.preview.rows;
  return {
    recognized: rows.length,
    ready: rows.filter((row) => !row.error && row.status === "ready" && !(row.notes ?? []).length).length,
    uncertain: rows.filter((row) => !row.error && (row.notes ?? []).length > 0).length,
    duplicates: rows.filter((row) => !row.error && row.status === "duplicate").length,
    errors: rows.filter((row) => row.error).length,
  };
}

/** Vorschlagskarte (Brief 104): Kennzahlen von hocX, Annahmen, Herkunft «Ohne KI gedeutet», drei Beispielzeilen. */
export function ImportProposalCard({
  item,
  onOpen,
  onDiscard,
  onAi,
  aiBusy = false,
}: {
  item: Extract<ImportItem, { kind: "proposal" }>;
  onOpen: () => void;
  onDiscard: () => void;
  /** 1.19 I5: «Mit KI deuten» (nur angeboten, wenn die Organisation es erlaubt und die Regeln etwas offen lassen). */
  onAi?: () => void;
  aiBusy?: boolean;
}) {
  const t = useTranslations("assistant.import");
  const ai = item.analysis.ai ?? null;
  const tFree = useTranslations("eventImport.freeImport");
  const numbers = counts(item.analysis);
  const name = item.input.kind === "file" ? item.input.file.name : t("textModeChip");
  const mapped = item.analysis.columns.filter((column) => column.header && ["date", "time", "end_time", "title", "location", "tag", "description"].includes(column.role));
  return (
    <section className="assistant-import-card" aria-label={t("proposal.title")}>
      <div className="assistant-card-head">
        <strong>{t("proposal.title")}</strong>
        {ai?.used ? <Badge variant="info">{t("proposal.withAi")}</Badge> : <Badge variant="neutral">{t("proposal.local")}</Badge>}
      </div>
      <p className="muted assistant-small">{name}</p>
      <dl className="assistant-import-tiles">
        {(["recognized", "ready", "uncertain", "duplicates"] as const).map((key) => (
          <div key={key} className={`assistant-import-tile${key === "uncertain" && numbers.uncertain ? " assistant-import-tile-warning" : ""}`}>
            <dt>{t(`proposal.tiles.${key}`)}</dt>
            <dd className="num">{numbers[key]}</dd>
          </div>
        ))}
      </dl>
      {item.analysis.year !== null || mapped.length || item.analysis.reading || item.analysis.questions.length ? (
        <div className="assistant-import-assumptions">
          <span className="assistant-label">{t("proposal.assumptions")}</span>
          <ul>
            {item.analysis.year !== null ? <li>{tFree(`year.${item.analysis.year_source ?? "next"}`, { year: item.analysis.year })}</li> : null}
            {item.analysis.reading ? <li>{tFree(item.analysis.reading.cropped ? "reading.wordsCropped" : "reading.words", { count: item.analysis.reading.words })}</li> : null}
            {mapped.slice(0, 4).map((column) => (
              <li key={column.index}>{t(column.source === "ai" ? "proposal.columnAi" : "proposal.column", { header: column.header, field: t(`proposal.roles.${column.role}`) })}</li>
            ))}
            {item.analysis.questions.length ? <li>{t("proposal.questions", { count: item.analysis.questions.length })}</li> : null}
          </ul>
        </div>
      ) : null}
      {item.analysis.preview.rows.length ? (
        <ul className="assistant-import-sample">
          {item.analysis.preview.rows.slice(0, 3).map((row) => (
            <li key={row.row_number}>
              <span className="num">{row.event_date ? formatWeekdayDate(row.event_date) : tFree("noDate")}</span>
              <span>{row.title ?? "–"}</span>
              {row.location ? <span className="muted">{row.location}</span> : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="assistant-message-text">{t("proposal.none")}</p>
      )}
      {ai && !item.discarded && !item.used ? <ImportAiNotice ai={ai} name={name} busy={aiBusy} onAi={onAi} /> : null}
      <p className="muted assistant-small">{t("proposal.nothingCreated")}</p>
      {item.discarded || item.used ? (
        <p className="muted assistant-small">{item.used ? t("proposal.used") : t("proposal.discarded")}</p>
      ) : (
        <div className="assistant-import-actions">
          <button type="button" className="button-ghost" onClick={onDiscard}>{t("proposal.discard")}</button>
          <button type="button" className="button-primary" onClick={onOpen} disabled={item.analysis.preview.rows.length === 0 && item.analysis.series.length === 0}>
            {t("proposal.open")}
          </button>
        </div>
      )}
    </section>
  );
}

/**
 * KI-Deutung auf der Vorschlagskarte (1.19 I5, Briefe 104/107): Angebot mit dem Bestätigungssatz je Datei (E5), Ergebnis
 * (verworfene, nicht belegte Werte) oder Grund, warum hocX nur lokal deutet. Nichts davon wird ohne Klick gesendet.
 */
export function ImportAiNotice({ ai, name, busy, onAi }: { ai: NonNullable<EventFreeImportAnalysis["ai"]>; name: string; busy: boolean; onAi?: () => void }) {
  const t = useTranslations("assistant.import.ai");
  const provider = ai.provider ?? t("providerFallback");
  if (ai.used) {
    return (
      <div className="assistant-import-ai" role="status">
        <p className="muted assistant-small">{t(ai.form === "columns" ? "usedColumns" : "usedText", { provider })}</p>
        {ai.dropped ? <p className="muted assistant-small">{t("dropped", { count: ai.dropped })}</p> : null}
      </div>
    );
  }
  if (ai.error) return <p className="assistant-note assistant-import-ai" role="status">{t(`errors.${ai.error}`)}</p>;
  if (ai.blocked && ai.blocked !== "not_needed") return <p className="muted assistant-small assistant-import-ai">{t(`blocked.${ai.blocked}`)}</p>;
  if (!ai.offered || !onAi) return null;
  return (
    <div className="assistant-import-ai" role="group" aria-label={t("offerTitle")}>
      <span className="assistant-label">{t("offerTitle")}</span>
      <p className="assistant-small">{t(ai.form === "columns" ? "confirmColumns" : "confirmText", { provider, name })}</p>
      <p className="muted assistant-small">{t("tariff", { count: ai.tariff })}</p>
      <div className="assistant-import-actions">
        <button type="button" className="button-secondary" disabled={busy} onClick={onAi}>{busy ? t("running") : t("run")}</button>
      </div>
    </div>
  );
}

/**
 * Vorschau im Dock (Briefe 105/108): Rückfragen, Entscheidungen, Karten, fester Fuss mit «… Termine übernehmen».
 * Gleiches Auswahlmodell wie der Termin-Import.
 */
export function ImportPreviewView({
  item,
  loading,
  committing,
  onAnswer,
  onBack,
  onImport,
}: {
  item: Extract<ImportItem, { kind: "proposal" }>;
  loading: boolean;
  committing: boolean;
  onAnswer: (answers: EventFreeImportAnswers) => void;
  onBack: () => void;
  onImport: (selectionOptions: ReturnType<ReturnType<typeof useEventImportSelection>["options"]>, confirmParts: string[] | null) => void;
}) {
  const t = useTranslations("eventImport");
  const tImport = useTranslations("assistant.import");
  const selection = useEventImportSelection();
  const titleRef = useRef<HTMLHeadingElement | null>(null);
  const preview = item.analysis.preview;
  const counted = selection.selection(preview);
  const { reset } = selection;
  useEffect(() => {
    reset(preview);
  }, [preview, reset]);
  useEffect(() => {
    titleRef.current?.focus();
  }, []);
  return (
    <section className="assistant-import-preview" aria-labelledby="assistant-import-preview-title">
      <div className="assistant-import-preview-scroll">
        <h3 id="assistant-import-preview-title" className="assistant-history-title" ref={titleRef} tabIndex={-1}>{tImport("preview.title")}</h3>
        <ProposalNotices analysis={item.analysis} answers={item.answers} loading={loading} onAnswer={onAnswer} />
        {selection.decisionsPanel(preview)}
        <EventImportCards analysis={item.analysis} selection={selection} />
      </div>
      <div className="assistant-import-preview-foot">
        <span className="muted assistant-small" aria-live="polite">
          {t("importModal.selectionSummary", { selected: counted.selected.length, total: preview.rows.length, skipped: counted.skipped })}
        </span>
        <div className="assistant-import-actions">
          <button type="button" className="button-ghost" onClick={onBack}>{tImport("preview.back")}</button>
          <button
            type="button"
            className="button-primary"
            disabled={committing || loading || counted.selected.length === 0 || counted.missingDecision}
            onClick={() => onImport(selection.options(preview), selection.confirmParts(preview))}
          >
            {committing ? tImport("preview.importing") : t("importModal.importRows", { count: counted.selected.length })}
          </button>
        </div>
      </div>
    </section>
  );
}

/** Ergebnis (Brief 106): angelegte Termine, Link zur Terminseite, «Rückgängig» mit Rückfrage. */
export function ImportResultCard({ item, onUndo, onClose }: { item: Extract<ImportItem, { kind: "result" }>; onUndo: () => void; onClose: () => void }) {
  const t = useTranslations("assistant.import");
  const created = item.result.events.slice(0, 5);
  return (
    <section className="assistant-import-card assistant-import-result" aria-label={t("result.title", { count: item.result.created_count })}>
      <div className="assistant-card-head">
        <Badge variant="success" dot>{t("result.title", { count: item.result.created_count })}</Badge>
      </div>
      {created.length ? (
        <ul className="assistant-import-sample">
          {created.map((event) => (
            <li key={event.id}>
              <span className="num">{formatDate(event.event_date)}</span>
              <span>{event.title}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {item.result.skipped_count ? <p className="muted assistant-small">{t("result.skipped", { count: item.result.skipped_count })}</p> : null}
      {item.undone ? (
        <p className="muted assistant-small">{t("result.undone", { count: item.undone.deleted_count, kept: item.undone.kept_count })}</p>
      ) : (
        <div className="assistant-import-actions">
          <Link href={"/events" as Route} className="button-secondary" onClick={onClose}>{t("result.showAll")}</Link>
          {item.result.batch_id ? <button type="button" className="button-ghost" onClick={onUndo}>{t("result.undo")}</button> : null}
        </div>
      )}
    </section>
  );
}

/** Rückgängig aus dem Dock: zeigt vorher, was gelöscht wird und was bleibt (useConfirm, danger). */
export function useImportUndo() {
  const t = useTranslations("eventImport.importBatches");
  const confirm = useConfirm();
  return async (batchId: string): Promise<EventImportUndoResult | null> => {
    const plan = await browserApiFetch<EventImportUndoPreview>(`/api/events/import-batches/${encodeURIComponent(batchId)}/undo-preview`);
    if (plan.status !== "active") return null;
    const parts = [t("confirm.deletes", { count: plan.delete_count })];
    if (plan.kept_count) parts.push(t("confirm.kept", { count: plan.kept_count }) + " " + plan.kept.map((kept) => `${formatDate(kept.event_date)} ${kept.title}`).join(", "));
    const ok = await confirm({ title: t("confirm.title"), message: parts.join(" "), confirmLabel: t("confirm.action", { count: plan.delete_count }), tone: "danger" });
    if (!ok) return null;
    return browserApiFetch<EventImportUndoResult>(`/api/events/import-batches/${encodeURIComponent(batchId)}/undo`, { method: "POST" });
  };
}

export function ImportPending({ children }: { children: ReactNode }) {
  return (
    <div className="assistant-run" role="status">
      <ol className="assistant-steps">
        <li className="assistant-step-current"><span className="assistant-spinner" aria-hidden="true" />{children}</li>
      </ol>
    </div>
  );
}
