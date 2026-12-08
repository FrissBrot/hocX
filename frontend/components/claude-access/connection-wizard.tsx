"use client";

import { FormEvent, useEffect, useId, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ClaudeIcon } from "@/components/claude-access/claude-icons";
import {
  EventFilterEditor,
  FileFilterEditor,
  PhotoFilterEditor,
  ProtocolFilterEditor,
  SubmissionFilterEditor,
  TodoFilterEditor,
} from "@/components/claude-access/filter-editors";
import { useSummaryBlocks } from "@/components/claude-access/shared";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { ApiError } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { createClaudeConnection, fetchClaudeOptions, prepareClaudeConnection, updateClaudeConnection } from "@/lib/claude-access/api";
import {
  clampConfig,
  configAreas,
  configProblems,
  defaultExpiry,
  emptyConfig,
  expiryChoices,
  summaryFromConfig,
  toggleArea,
  type ConfigProblem,
} from "@/lib/claude-access/config";
import { applyPreset, availablePresets, initialPreset, type ClaudePresetId } from "@/lib/claude-access/presets";
import type {
  ClaudeAccessMe,
  ClaudeArea,
  ClaudeConnection,
  ClaudeConnectionConfig,
  ClaudeConnectionState,
  ClaudeFilterOptions,
} from "@/lib/claude-access/types";
import { remainingLabel, useConnectionStatus } from "@/lib/claude-access/use-connection-status";
import { useLivePreview, type LivePreview } from "@/lib/claude-access/use-live-preview";
import { formatDate, formatInteger, formatTimestampDate } from "@/lib/utils/format";

type Step = "purpose" | "areas" | "filters" | "review" | "connect";
const CREATE_STEPS: Step[] = ["purpose", "areas", "filters", "review", "connect"];
const EDIT_STEPS: Step[] = ["purpose", "areas", "filters", "review"];
const NAME_MAX = 80;
const FORM_ID = "claude-wizard-form";
/** Laufzeit beim Bearbeiten: 0 = unverändert lassen */
const KEEP_EXPIRY = 0;
const DAY_MS = 24 * 60 * 60 * 1000;

const EMPTY_OPTIONS: ClaudeFilterOptions = {
  templates: [], albums: [], photo_sources: [], photo_tags: [], file_sources: [], file_tags: [], assignments: [], todo_tags: [], event_tags: [],
};

/** ISO-Datum (JJJJ-MM-TT) in `days` Tagen, für «gültig bis». */
function isoInDays(days: number, now: number = Date.now()): string {
  return new Date(now + days * DAY_MS).toISOString().slice(0, 10);
}

/** Hat das Backend eine frische Bestätigung verlangt, die nicht zustande kam (Dialog abgebrochen oder
 * keiner da)? Dann ist nichts gespeichert - das muss im Editor stehen bleiben (Bugfix 1.12). */
function stepUpMissing(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 403) return false;
  const detail = error.detail as { code?: unknown } | null | undefined;
  // 1.13: neue Verbindung verlangt die Bestätigung genau dieser Anfrage (action_confirmation_required)
  return detail?.code === "step_up_required" || detail?.code === "action_confirmation_required";
}

function stateFromConnection(connection: ClaudeConnection): ClaudeConnectionState {
  return {
    id: connection.id, status: connection.status, effective_status: connection.effective_status, restriction_reasons: connection.restriction_reasons,
    pending_until: connection.pending_until, authorized_at: connection.authorized_at, expires_at: connection.expires_at, client_host: connection.client_host,
  };
}

/**
 * Assistent «Claude verbinden» (Design 2026-12-02): Zweck und Laufzeit · Bereiche · Eingrenzen ·
 * Prüfen und freigeben · In Claude verbinden. Rechts (bzw. unten auf schmalen Bildschirmen) die
 * Live-Vorschau «Was Claude sehen würde» aus echten Zahlen. Beim Bearbeiten dieselben Schritte
 * ohne den letzten. Step-up verlangt das Backend beim Anlegen, Erweitern und Neu-Vorbereiten; den
 * Dialog öffnet browserApiFetch selbst (bevorzugter Faktor vorgewählt).
 */
export function ConnectionWizard({
  open,
  me,
  connection,
  onClose,
  onSaved,
}: {
  open: boolean;
  me: ClaudeAccessMe;
  /** gesetzt: bestehende Verbindung bearbeiten */
  connection?: ClaudeConnection | null;
  onClose: () => void;
  /** Nach Anlegen/Speichern/Neu-Vorbereiten und sobald Claude verbunden ist (Liste neu laden) */
  onSaved: (connection: ClaudeConnection | null) => void;
}) {
  const t = useTranslations("claudeAccess.wizard");
  const tAccess = useTranslations("claudeAccess");
  const locale = useLocale();
  const showToast = useToast();
  const editing = Boolean(connection);
  const steps = editing ? EDIT_STEPS : CREATE_STEPS;
  const allowed = me.areas_allowed;

  const [step, setStep] = useState<Step>("purpose");
  const [preset, setPreset] = useState<ClaudePresetId>("custom");
  const [name, setName] = useState("");
  const [expiry, setExpiry] = useState<number>(defaultExpiry(me.max_expiry_days, me.default_expiry_days));
  const [config, setConfig] = useState<ClaudeConnectionConfig>(emptyConfig());
  const [options, setOptions] = useState<ClaudeFilterOptions | null>(null);
  const [optionsFailed, setOptionsFailed] = useState(false);
  // Quelle «Abgabebox» bei Fotos/Dateien gilt nur für die hier gewählten Abgaben (Hinweis, 1.10.2)
  const submissionNames = (options?.assignments ?? [])
    .filter((assignment) => config.submissions?.assignment_ids.includes(assignment.id))
    .map((assignment) => assignment.name);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [hint, setHint] = useState("");
  // Speichern fehlgeschlagen: bleibende Meldung mit «Erneut» in der Fussleiste (nicht nur ein Toast)
  const [saveError, setSaveError] = useState<{ stepUp: boolean; message: string } | null>(null);
  const retryRef = useRef<HTMLButtonElement | null>(null);
  const [created, setCreated] = useState<ClaudeConnection | null>(null);
  const [initialState, setInitialState] = useState<ClaudeConnectionState | null>(null);
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const bodyRef = useRef<HTMLFormElement | null>(null);
  const firstRender = useRef(true);
  const focusArea = useRef<ClaudeArea | null>(null);
  const presetName = useRef("");

  const presetLabel = (id: ClaudePresetId) => (id === "report" ? t("presets.report.name", { year: new Date().getFullYear() }) : id === "custom" ? "" : t(`presets.${id}.name`));

  // Nur beim Öffnen zurücksetzen (bzw. mit der Verbindung vorbelegen, gekürzt auf die Obergrenze);
  // ein neues `me` nach dem Speichern darf den Schritt «In Claude verbinden» nicht zurücksetzen.
  const wasOpen = useRef(false);
  useEffect(() => {
    const opening = open && !wasOpen.current;
    wasOpen.current = open;
    if (!opening) return;
    setStep("purpose");
    setConsent(false);
    setHint("");
    setSaveError(null);
    setCreated(null);
    setInitialState(null);
    firstRender.current = true;
    if (connection) {
      setPreset("custom");
      setName(connection.name);
      setExpiry(KEEP_EXPIRY);
      setConfig(clampConfig(connection.config, me));
      presetName.current = "";
    } else {
      const start = initialPreset(allowed);
      setPreset(start);
      setConfig(applyPreset(emptyConfig(), start, allowed));
      presetName.current = presetLabel(start);
      setName(presetName.current);
      setExpiry(defaultExpiry(me.max_expiry_days, me.default_expiry_days));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, connection, me]);

  useEffect(() => {
    if (!open || options) return;
    let cancelled = false;
    fetchClaudeOptions()
      .then((loaded) => {
        if (!cancelled) setOptions(loaded ?? EMPTY_OPTIONS);
      })
      .catch(() => {
        if (!cancelled) setOptionsFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [open, options]);

  // Fokus auf die Überschrift des neuen Schritts (wird vorgelesen), bzw. auf den Bereich, den
  // «Ändern» angesprungen hat. Nicht beim Öffnen: dort setzt Modal den Fokus.
  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    const area = focusArea.current;
    focusArea.current = null;
    const target = area ? bodyRef.current?.querySelector<HTMLElement>(`[data-area="${area}"] .claude-filter-title`) : null;
    if (target) {
      target.focus();
      target.scrollIntoView?.({ block: "start" });
    } else {
      bodyRef.current?.scrollTo?.({ top: 0 });
      headingRef.current?.focus();
    }
  }, [step]);

  const areas = configAreas(config);
  const problems = configProblems(config);
  const nameLength = name.trim().length;
  const nameValid = nameLength !== 0 && nameLength <= NAME_MAX;
  const stepIndex = steps.indexOf(step);
  const showPreview = step === "areas" || step === "filters" || step === "review";
  const preview = useLivePreview(config, open && showPreview);
  const status = useConnectionStatus(created?.id ?? null, open && step === "connect", initialState);
  const connected = status?.status === "active";

  // Verbunden: Liste im Profil neu laden (einmal)
  const reported = useRef(false);
  useEffect(() => {
    if (connected && !reported.current) {
      reported.current = true;
      onSaved(null);
    }
    if (!connected) reported.current = false;
  }, [connected, onSaved]);

  const blocked = (): string => {
    if (step === "purpose") return nameValid ? "" : t("blocked.name");
    if (step === "areas") return areas.length > 0 ? "" : t("blocked.areas");
    if (step === "filters") return problems.length > 0 ? problemText(problems[0]) : "";
    if (step === "review") return consent ? "" : t("blocked.consent");
    return "";
  };

  function problemText(problem: ConfigProblem): string {
    if (problem === "submissions_none") return t("blocked.submissions");
    if (problem === "no_area") return t("blocked.areas");
    if (problem.endsWith("_no_release")) return t("blocked.noRelease", { area: tAccess(`areas.${problem.replace("_no_release", "")}`) });
    const area = problem.replace("_range", "") as ClaudeArea;
    return t("blocked.range", { area: tAccess(`areas.${area}`) });
  }

  // Meldung erschienen: Fokus auf «Erneut», damit Enter direkt wieder speichert
  useEffect(() => {
    if (saveError) retryRef.current?.focus();
  }, [saveError]);

  function go(next: Step) {
    setHint("");
    setSaveError(null);
    setStep(next);
  }

  function submit(event?: FormEvent) {
    event?.preventDefault();
    if (busy) return;
    if (step === "connect") {
      onClose();
      return;
    }
    const reason = blocked();
    if (reason) {
      setHint(reason);
      return;
    }
    if (step === "review") {
      void save();
      return;
    }
    go(steps[stepIndex + 1]);
  }

  function back() {
    if (stepIndex > 0 && step !== "connect") go(steps[stepIndex - 1]);
  }

  async function save() {
    setBusy(true);
    setSaveError(null);
    try {
      const input = { name: name.trim(), config };
      if (connection) {
        const saved = await updateClaudeConnection(connection.id, expiry === KEEP_EXPIRY ? input : { ...input, expires_in_days: expiry }, t("stepUpReason"));
        onSaved(saved);
        showToast(t("toasts.updated", { name: saved.name }), "success");
        onClose();
      } else {
        const saved = await createClaudeConnection({ ...input, expires_in_days: expiry }, t("stepUpReason"));
        onSaved(saved);
        showToast(t("toasts.created", { name: saved.name }), "success");
        setCreated(saved);
        setInitialState(stateFromConnection(saved));
        go("connect");
      }
    } catch (error) {
      // Nie still: Erweitern ohne Bestätigung (abgebrochen, kein Dialog) bzw. jeder andere Fehler
      // bleibt sichtbar im Editor, bis erneut gespeichert oder der Schritt gewechselt wird.
      const stepUp = stepUpMissing(error);
      const message = stepUp ? t("saveError.stepUp") : t("saveError.failed", { message: apiErrorMessage(error, tAccess, "errors", t("toasts.failed")) });
      setSaveError({ stepUp, message });
      if (!stepUp) showToast(apiErrorMessage(error, tAccess, "errors", t("toasts.failed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function prepareAgain() {
    if (!created) return;
    setBusy(true);
    try {
      const saved = await prepareClaudeConnection(created.id, t("stepUpReason"));
      setCreated(saved);
      setInitialState(stateFromConnection(saved));
      onSaved(saved);
      showToast(tAccess("user.toasts.prepared", { name: saved.name }), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tAccess, "errors", t("toasts.failed")), "error");
    } finally {
      setBusy(false);
    }
  }

  function choosePreset(id: ClaudePresetId) {
    setPreset(id);
    setConfig((current) => applyPreset(current, id, allowed));
    const label = presetLabel(id);
    // Den Namen nur ersetzen, solange er leer ist oder noch der Vorschlag der letzten Vorlage
    if (label && (name.trim() === "" || name === presetName.current)) setName(label);
    presetName.current = label;
    setHint("");
  }

  function setArea(area: ClaudeArea, on: boolean) {
    setConfig((current) => toggleArea(current, area, on));
    setPreset("custom");
    setHint("");
  }

  function editArea(area: ClaudeArea) {
    focusArea.current = area;
    go("filters");
  }

  // Zahl je Bereich als Text («41 Protokolle»; noch unbekannt: «…»)
  const countText = (area: ClaudeArea): string | null => {
    const value = preview.counts[area];
    if (value === null || value === undefined) return preview.failed ? null : t("preview.counting");
    return tAccess(`preview.${area}`, { count: value, formatted: formatInteger(value, locale) });
  };

  const summaryBlocks = useSummaryBlocks()(summaryFromConfig(config, options));
  const lines = Object.fromEntries(summaryBlocks.map((block) => [block.area, block.lines])) as Partial<Record<ClaudeArea, string[]>>;

  const untilIso = expiry === KEEP_EXPIRY ? (connection?.expires_at ?? null) : isoInDays(expiry);
  const untilText = untilIso ? (expiry === KEEP_EXPIRY ? formatTimestampDate(untilIso) : formatDate(untilIso)) : "—";

  const title = editing ? t("titleEdit") : t("title");
  const subtitle = editing && connection
    ? (connection.expires_at ? t("subtitleEdit", { name: connection.name, date: formatTimestampDate(connection.expires_at) }) : connection.name)
    : t("subtitle");
  const stepLabel = (item: Step) => (item === "review" && editing ? t("flow.reviewEdit") : t(`flow.${item}`));
  const heads = step === "connect" && connected ? "connected" : step === "review" && editing ? "reviewEdit" : step;

  const details: Record<Step, string> = {
    purpose: name.trim() || t("detail.noName"),
    areas: areas.length > 0 ? areas.map((area) => tAccess(`areas.${area}`)).join(", ") : t("detail.noAreas"),
    filters: stepIndex >= 2 ? (problems.length > 0 ? t("detail.filtersIncomplete") : t("detail.filtersSet")) : t("detail.filters"),
    review: editing ? t("detail.reviewEdit") : t("detail.review"),
    connect: t("detail.connect"),
  };

  const header = (
    <div className="claude-wizard-head">
      <span className="claude-wizard-head-icon"><ClaudeIcon name="link" size={20} /></span>
      <div className="claude-wizard-head-text">
        <h2 id="claude-wizard-title">{title}</h2>
        <p>{subtitle}</p>
      </div>
    </div>
  );

  const nextLabel = step === "review" ? (editing ? t("actions.saveChanges") : t("actions.create")) : step === "connect" ? t("actions.finish") : t("actions.next");
  const canProceed = blocked() === "";

  const footer = (
    <div className="claude-wizard-foot">
      {step !== "connect" ? (
        <button type="button" className="button-ghost claude-wizard-cancel" onClick={onClose}>
          {t("actions.cancel")}
        </button>
      ) : null}
      <span className="claude-wizard-foot-right">
        {stepIndex > 0 && step !== "connect" ? (
          <button type="button" className="button-secondary" onClick={back} disabled={busy}>
            {t("actions.back")}
          </button>
        ) : null}
        <button type="submit" form={FORM_ID} className={canProceed ? "button-primary" : "button-primary claude-wizard-next-blocked"}
          aria-disabled={!canProceed || undefined} disabled={busy} aria-describedby={hint ? "claude-wizard-hint" : undefined}>
          {nextLabel}
        </button>
      </span>
      {hint ? <span id="claude-wizard-hint" className="claude-wizard-hint" role="status">{hint}</span> : null}
      {saveError && step === "review" ? (
        <div className="claude-wizard-save-error">
          <StatusBanner tone="error" message={saveError.message} />
          {/* Erneut wie «Speichern»: dieselben Prüfungen (Hinweis bestätigt), dann ggf. Faktor-Dialog */}
          <button type="button" ref={retryRef} className="button-secondary" onClick={() => submit()} disabled={busy}>
            {saveError.stepUp ? t("saveError.retryStepUp") : t("saveError.retry")}
          </button>
        </div>
      ) : null}
    </div>
  );

  return (
    <Modal open={open} title={title} onClose={onClose} size="wide" className="claude-wizard" header={header} footer={footer}>
      <div className="claude-wizard-frame">
        <div className="claude-wizard-mprog">
          <span>
            {t("stepOf", { step: stepIndex + 1, total: steps.length })} · <strong>{stepLabel(step)}</strong>
          </span>
          <span className="claude-wizard-progress" role="progressbar" aria-valuemin={1} aria-valuemax={steps.length} aria-valuenow={stepIndex + 1}
            aria-label={t("progressLabel")}>
            <span style={{ width: `${Math.round(((stepIndex + 1) / steps.length) * 100)}%` }} />
          </span>
        </div>
        <div className="claude-wizard-main">
          <nav className="claude-wizard-rail" aria-label={t("stepsLabel")}>
            <ol>
              {steps.map((item, index) => {
                const current = index === stepIndex;
                const done = index < stepIndex || (item === "connect" && connected);
                return (
                  <li key={item} className={current ? "claude-rail-step claude-rail-step-current" : done ? "claude-rail-step claude-rail-step-done" : "claude-rail-step"}
                    aria-current={current ? "step" : undefined}>
                    <span className="claude-rail-dot" aria-hidden="true">{done ? <ClaudeIcon name="check" size={13} strokeWidth={3} /> : index + 1}</span>
                    <span className="claude-rail-text">
                      <span className="claude-rail-label">{stepLabel(item)}</span>
                      <span className="claude-rail-detail">{details[item]}</span>
                    </span>
                  </li>
                );
              })}
            </ol>
            <p className="claude-rail-note">
              <ClaudeIcon name="shield" size={14} />
              <span>{t("railNote")}</span>
            </p>
          </nav>

          <form id={FORM_ID} ref={bodyRef} className="claude-wizard-body" onSubmit={submit} noValidate>
            <div className="claude-wizard-intro">
              <h3 ref={headingRef} tabIndex={-1} className="claude-wizard-heading">{t(`heads.${heads}.title`)}</h3>
              <p className="muted">{t(`heads.${heads}.lead`)}</p>
            </div>

            {step === "purpose" ? (
              <PurposeStep
                allowed={allowed}
                preset={preset}
                onPreset={choosePreset}
                name={name}
                onName={(value) => { setName(value); setHint(""); }}
                expiry={expiry}
                onExpiry={setExpiry}
                editing={editing}
                maxDays={me.max_expiry_days}
                untilText={untilText}
              />
            ) : null}

            {step === "areas" ? <AreasStep me={me} config={config} onArea={setArea} /> : null}

            {step === "filters" ? (
              <div className="claude-filter-list">
                {optionsFailed ? <StatusBanner tone="error" message={t("optionsFailed")} /> : null}
                {config.protocols ? (
                  <ProtocolFilterEditor value={config.protocols} onChange={(protocols) => setConfig((current) => ({ ...current, protocols }))}
                    templates={(options ?? EMPTY_OPTIONS).templates} forceMask={me.force_name_masking} count={countText("protocols")} />
                ) : null}
                {config.events ? (
                  <EventFilterEditor value={config.events} onChange={(events) => setConfig((current) => ({ ...current, events }))}
                    tags={(options ?? EMPTY_OPTIONS).event_tags ?? []} forceMask={me.force_name_masking} count={countText("events")} />
                ) : null}
                {config.todos ? (
                  <TodoFilterEditor value={config.todos} onChange={(todos) => setConfig((current) => ({ ...current, todos }))}
                    tags={(options ?? EMPTY_OPTIONS).todo_tags ?? []} forceMask={me.force_name_masking} count={countText("todos")} />
                ) : null}
                {config.files ? (
                  <FileFilterEditor value={config.files} onChange={(files) => setConfig((current) => ({ ...current, files }))}
                    options={options ?? EMPTY_OPTIONS} forceMask={me.force_name_masking} count={countText("files")}
                    submissionNames={submissionNames} />
                ) : null}
                {config.photos ? (
                  <PhotoFilterEditor value={config.photos} onChange={(photos) => setConfig((current) => ({ ...current, photos }))}
                    options={options ?? EMPTY_OPTIONS} originalsAllowed={me.allow_photo_originals} count={countText("photos")}
                    submissionNames={submissionNames} />
                ) : null}
                {config.submissions ? (
                  <SubmissionFilterEditor value={config.submissions} onChange={(submissions) => setConfig((current) => ({ ...current, submissions }))}
                    assignments={(options ?? EMPTY_OPTIONS).assignments ?? []} forceMask={me.force_name_masking} count={countText("submissions")} />
                ) : null}
              </div>
            ) : null}

            {step === "review" ? (
              <ReviewStep
                name={name.trim()}
                validity={expiry === KEEP_EXPIRY ? t("review.validKeep", { date: untilText }) : t("review.validValue", { count: expiry, date: untilText })}
                areas={areas}
                lines={lines}
                countText={countText}
                onEdit={editArea}
                consent={consent}
                onConsent={(value) => { setConsent(value); setHint(""); setSaveError(null); }}
                editing={editing}
              />
            ) : null}

            {step === "connect" ? (
              <ConnectStep connectorUrl={me.connector_url} status={status} busy={busy} onPrepare={() => void prepareAgain()} />
            ) : null}
          </form>

          {showPreview ? <PreviewAside areas={areas} preview={preview} countText={countText} lines={lines} /> : null}
        </div>
        {showPreview ? <MobilePreviewLine areas={areas} countText={countText} /> : null}
        {showPreview ? <PreviewAnnouncement areas={areas} preview={preview} countText={countText} /> : null}
      </div>
    </Modal>
  );
}

// ── Schritt 1: Zweck und Laufzeit ──────────────────────────────────────────────────────────

function PurposeStep({ allowed, preset, onPreset, name, onName, expiry, onExpiry, editing, maxDays, untilText }: {
  allowed: ClaudeArea[];
  preset: ClaudePresetId;
  onPreset: (id: ClaudePresetId) => void;
  name: string;
  onName: (value: string) => void;
  expiry: number;
  onExpiry: (days: number) => void;
  editing: boolean;
  maxDays: number;
  untilText: string;
}) {
  const t = useTranslations("claudeAccess.wizard");
  const groupName = useId();
  const expiryLabelId = useId();
  const choices = editing ? [KEEP_EXPIRY, ...expiryChoices(maxDays)] : expiryChoices(maxDays);
  return (
    <>
      <fieldset className="claude-presets">
        <legend className="field-label">{t("presets.legend")}</legend>
        <div className="claude-card-grid">
          {availablePresets(allowed).map((item) => {
            const selected = preset === item.id;
            return (
              <label key={item.id} className={selected ? "claude-choice-card claude-choice-card-on" : "claude-choice-card"}>
                <input type="radio" name={groupName} className="claude-choice-input" checked={selected} onChange={() => onPreset(item.id)} />
                <span className="claude-choice-icon"><ClaudeIcon name={item.id} /></span>
                <span className="claude-choice-text">
                  <strong>{t(`presets.${item.id}.label`)}</strong>
                  <span>{t(`presets.${item.id}.description`)}</span>
                </span>
              </label>
            );
          })}
        </div>
        <span className="field-help">{t("presets.help")}</span>
      </fieldset>
      <label className="field-stack claude-name-field">
        <span className="field-label">{t("name.label")}</span>
        <input value={name} maxLength={NAME_MAX} onChange={(event) => onName(event.target.value)} />
        <span className="field-help">{t("name.help")}</span>
      </label>
      <div className="field-stack">
        <span className="field-label" id={expiryLabelId}>{editing ? t("expiry.labelEdit") : t("expiry.label")}</span>
        <div className="claude-segments" role="radiogroup" aria-labelledby={expiryLabelId}>
          {choices.map((days) => (
            <label key={days} className={expiry === days ? "claude-segment claude-segment-on" : "claude-segment"}>
              <input type="radio" name={`${groupName}-expiry`} className="claude-choice-input" checked={expiry === days} onChange={() => onExpiry(days)} />
              {days === KEEP_EXPIRY ? t("expiry.keep") : t("expiry.days", { count: days })}
            </label>
          ))}
        </div>
        <span className="field-help">
          {expiry === KEEP_EXPIRY ? t("expiry.hintKeep", { date: untilText, max: maxDays }) : t("expiry.hint", { date: untilText, max: maxDays })}
        </span>
      </div>
    </>
  );
}

// ── Schritt 2: Bereiche ────────────────────────────────────────────────────────────────────

const AREA_WARNINGS: Partial<Record<ClaudeArea, true>> = { photos: true, submissions: true };

function AreasStep({ me, config, onArea }: { me: ClaudeAccessMe; config: ClaudeConnectionConfig; onArea: (area: ClaudeArea, on: boolean) => void }) {
  const t = useTranslations("claudeAccess.wizard");
  const tAccess = useTranslations("claudeAccess");
  const locked = me.available_areas.filter((area) => !me.areas_allowed.includes(area));
  return (
    <>
      <fieldset className="claude-presets">
        <legend className="visually-hidden">{t("flow.areas")}</legend>
        <div className="claude-card-grid">
          {me.areas_allowed.map((area) => {
            const on = Boolean(config[area]);
            return (
              <label key={area} className={on ? "claude-area-card claude-area-card-on" : "claude-area-card"}>
                <span className="claude-area-card-head">
                  <span className="claude-choice-icon"><ClaudeIcon name={area} size={17} /></span>
                  <strong>{tAccess(`areas.${area}`)}</strong>
                  <input type="checkbox" className="claude-area-check" checked={on} onChange={(event) => onArea(area, event.target.checked)} />
                </span>
                <span className="claude-area-card-desc">{t(`areaCards.${area}`)}</span>
                {AREA_WARNINGS[area] ? (
                  <span className="claude-area-card-warn">
                    <ClaudeIcon name="warning" size={13} />
                    {t(`areaWarnings.${area}`)}
                  </span>
                ) : null}
              </label>
            );
          })}
        </div>
      </fieldset>
      {locked.length > 0 ? (
        <p className="field-help">{t("areasLocked", { areas: locked.map((area) => tAccess(`areas.${area}`)).join(", "), count: locked.length })}</p>
      ) : null}
    </>
  );
}

// ── Schritt 4: Prüfen und freigeben ────────────────────────────────────────────────────────

function ReviewStep({ name, validity, areas, lines, countText, onEdit, consent, onConsent, editing }: {
  name: string;
  validity: string;
  areas: ClaudeArea[];
  lines: Partial<Record<ClaudeArea, string[]>>;
  countText: (area: ClaudeArea) => string | null;
  onEdit: (area: ClaudeArea) => void;
  consent: boolean;
  onConsent: (value: boolean) => void;
  editing: boolean;
}) {
  const t = useTranslations("claudeAccess.wizard");
  const tAccess = useTranslations("claudeAccess");
  return (
    <>
      <dl className="claude-review-meta">
        <div>
          <dt>{t("review.name")}</dt>
          <dd>{name || "—"}</dd>
        </div>
        <div>
          <dt>{t("review.valid")}</dt>
          <dd>{validity}</dd>
        </div>
        <div>
          <dt>{t("review.access")}</dt>
          <dd>{t("review.readOnly")}</dd>
        </div>
      </dl>
      <ul className="claude-review-list">
        {areas.map((area) => (
          <li key={area} className="claude-review-item">
            <span className="claude-review-icon"><ClaudeIcon name={area} size={16} /></span>
            <span className="claude-review-text">
              <span className="claude-review-title">
                <strong>{tAccess(`areas.${area}`)}</strong>
                {countText(area) ? <span className="claude-review-count num">{countText(area)}</span> : null}
              </span>
              <span className="claude-tags">
                {(lines[area] ?? []).map((line) => <span key={line} className="claude-tag">{line}</span>)}
              </span>
            </span>
            <button type="button" className="button-ghost claude-review-edit" onClick={() => onEdit(area)}
              aria-label={t("review.editAria", { area: tAccess(`areas.${area}`) })}>
              {t("review.edit")}
            </button>
          </li>
        ))}
      </ul>
      <div className="claude-consent-box">
        <p>{t("notice")}</p>
        <label className="checkbox-row claude-consent-check">
          <input type="checkbox" checked={consent} onChange={(event) => onConsent(event.target.checked)} />
          <span>{t("consent")}</span>
        </label>
      </div>
      {!editing ? (
        <p className="claude-stepup-hint">
          <ClaudeIcon name="lock" size={14} />
          <span>{t("stepUpHint")}</span>
        </p>
      ) : null}
    </>
  );
}

// ── Schritt 5: In Claude verbinden ─────────────────────────────────────────────────────────

const HOWTO = ["1", "2", "3", "4"] as const;

function ConnectStep({ connectorUrl, status, busy, onPrepare }: {
  connectorUrl: string | null;
  status: ClaudeConnectionState | null;
  busy: boolean;
  onPrepare: () => void;
}) {
  const t = useTranslations("claudeAccess.wizard.connect");
  const showToast = useToast();
  const [now, setNow] = useState(() => Date.now());
  const [copied, setCopied] = useState(false);
  const connected = status?.status === "active";
  const remaining = remainingLabel(status?.pending_until, now);
  const expired = !connected && status?.status === "pending" && remaining === null;

  useEffect(() => {
    if (connected || expired) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [connected, expired]);

  async function copy() {
    if (!connectorUrl) return;
    try {
      await navigator.clipboard.writeText(connectorUrl);
      setCopied(true);
      showToast(t("copied"), "success");
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Zwischenablage gesperrt: die Adresse steht sichtbar da und lässt sich markieren
    }
  }

  return (
    <>
      <div aria-live="polite">
        {connected ? (
          <div className="claude-connect-done">
            <ClaudeIcon name="success" size={22} />
            <span><strong>{t("connectedTitle")}</strong> {t("connectedText")}</span>
          </div>
        ) : expired ? (
          <div className="claude-connect-expired">
            <StatusBanner tone="warning" message={t("expired")} />
            <div>
              <button type="button" className="button-secondary" onClick={onPrepare} disabled={busy}>{t("prepare")}</button>
            </div>
          </div>
        ) : (
          <div className="claude-connect-waiting">
            <span className="claude-pulse" aria-hidden="true" />
            <span className="claude-connect-waiting-text"><strong>{t("waitingTitle")}</strong> {t("waitingText")}</span>
            {remaining ? <span className="claude-connect-countdown num">{t("remaining", { time: remaining })}</span> : null}
          </div>
        )}
      </div>
      {connectorUrl ? (
        <div className="field-stack">
          <span className="field-label" id="claude-connector-url-label">{t("urlLabel")}</span>
          <div className="claude-connector-url-row">
            <code className="claude-connector-url" aria-labelledby="claude-connector-url-label">{connectorUrl}</code>
            <button type="button" className="button-primary claude-copy-button" onClick={() => void copy()}>
              <ClaudeIcon name="copy" size={15} />
              {copied ? t("copyDone") : t("copy")}
            </button>
          </div>
          <span className="field-help">{t("urlHelp")}</span>
        </div>
      ) : (
        <StatusBanner tone="warning" message={t("noConnector")} />
      )}
      <ol className="claude-howto-list">
        {HOWTO.map((n) => (
          <li key={n} className={connected ? "claude-howto-item claude-howto-item-done" : "claude-howto-item"}>
            <span className="claude-howto-dot" aria-hidden="true">{n}</span>
            <span className="claude-howto-text">
              <strong>{t(`steps.${n}.title`)}</strong>
              <span>{t(`steps.${n}.text`)}</span>
            </span>
          </li>
        ))}
      </ol>
      <p className="field-help">{t("teamHint")}</p>
    </>
  );
}

// ── Vorschau ───────────────────────────────────────────────────────────────────────────────

const NEVER = ["finance", "drafts", "cloud", "write"] as const;

function PreviewAside({ areas, preview, countText, lines }: {
  areas: ClaudeArea[];
  preview: LivePreview;
  countText: (area: ClaudeArea) => string | null;
  lines: Partial<Record<ClaudeArea, string[]>>;
}) {
  const t = useTranslations("claudeAccess.wizard.preview");
  const tAccess = useTranslations("claudeAccess");
  const locale = useLocale();
  return (
    <aside className="claude-wizard-preview" aria-label={t("title")} aria-busy={preview.loading}>
      <span className="field-label">{t("title")}</span>
      {areas.length === 0 ? <p className="field-help">{t("empty")}</p> : null}
      {preview.failed ? <p className="field-help claude-help-warning">{tAccess("preview.failed")}</p> : null}
      <ul className="claude-preview-list">
        {areas.map((area) => {
          const value = preview.counts[area];
          return (
            <li key={area}>
              <span className="claude-preview-row">
                <span>{tAccess(`areas.${area}`)}</span>
                <span className="claude-preview-number num" aria-label={countText(area) ?? undefined}>
                  {typeof value === "number" ? formatInteger(value, locale) : "…"}
                </span>
              </span>
              <span className="claude-preview-hint">{(lines[area] ?? [])[0] ?? ""}</span>
            </li>
          );
        })}
      </ul>
      <div className="claude-preview-never">
        <span className="field-label">{t("never")}</span>
        {NEVER.map((item) => (
          <span key={item} className="claude-preview-never-item">
            <ClaudeIcon name="never" size={13} strokeWidth={2} />
            {t(`neverItems.${item}`)}
          </span>
        ))}
      </div>
    </aside>
  );
}

/** Schmale Dialoge: Vorschau als eine Zeile über der Fussleiste (statt der rechten Spalte). */
function MobilePreviewLine({ areas, countText }: { areas: ClaudeArea[]; countText: (area: ClaudeArea) => string | null }) {
  const t = useTranslations("claudeAccess.wizard.preview");
  const text = areas.length > 0 ? areas.map((area) => countText(area) ?? "…").join(", ") : t("nothing");
  return (
    <div className="claude-wizard-mprev" aria-hidden="true">
      {t.rich("line", { counts: text, strong: (chunks) => <strong>{chunks}</strong> })}
    </div>
  );
}

/**
 * Ansage für Screenreader in jeder Breite: neue Zahlen erst, wenn sie da sind (nicht bei jedem
 * Zwischenstand «…»), höflich und ohne den Fokus zu bewegen.
 */
function PreviewAnnouncement({ areas, preview, countText }: { areas: ClaudeArea[]; preview: LivePreview; countText: (area: ClaudeArea) => string | null }) {
  const t = useTranslations("claudeAccess.wizard.preview");
  const [text, setText] = useState("");
  const ready = !preview.loading && areas.every((area) => preview.counts[area] !== null && preview.counts[area] !== undefined);
  const current = areas.length > 0 ? areas.map((area) => countText(area) ?? "").join(", ") : t("nothing");
  useEffect(() => {
    if (ready) setText(t("announce", { counts: current }));
  }, [ready, current, t]);
  return <span className="visually-hidden" aria-live="polite">{text}</span>;
}
