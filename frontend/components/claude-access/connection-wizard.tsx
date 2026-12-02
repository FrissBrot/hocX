"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import {
  EventFilterEditor,
  FileFilterEditor,
  PhotoFilterEditor,
  ProtocolFilterEditor,
  SubmissionFilterEditor,
  TodoFilterEditor,
} from "@/components/claude-access/filter-editors";
import { ConnectorHowTo } from "@/components/claude-access/connector-how-to";
import { ConnectionPreview } from "@/components/claude-access/connection-preview";
import { ConfigSummaryList } from "@/components/claude-access/shared";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { apiErrorMessage } from "@/lib/api/error-message";
import { createClaudeConnection, fetchClaudeOptions, updateClaudeConnection } from "@/lib/claude-access/api";
import {
  clampConfig,
  configAreas,
  configProblems,
  defaultExpiry,
  emptyConfig,
  expiryChoices,
  summaryFromConfig,
  toggleArea,
} from "@/lib/claude-access/config";
import type { ClaudeAccessMe, ClaudeArea, ClaudeConnection, ClaudeConnectionConfig, ClaudeFilterOptions } from "@/lib/claude-access/types";

type Step = "name" | "areas" | "filters" | "summary" | "done";
const STEPS: Exclude<Step, "done">[] = ["name", "areas", "filters", "summary"];
const NAME_MAX = 80;
const FORM_ID = "claude-wizard-form";
/** Laufzeit beim Bearbeiten: 0 = unverändert lassen */
const KEEP_EXPIRY = 0;

const EMPTY_OPTIONS: ClaudeFilterOptions = {
  templates: [], albums: [], photo_sources: [], photo_tags: [], file_sources: [], file_tags: [], assignments: [], todo_tags: [], event_tags: [],
};

/**
 * Assistent «Claude verbinden» (Plan Abschnitt 6): Name und Ablauf · Bereiche · Filter je Bereich ·
 * Zusammenfassung mit Vorschau und Einwilligung · Connector-URL. Beim Bearbeiten derselbe Ablauf
 * ohne den letzten Schritt. Step-up verlangt das Backend beim Anlegen und Erweitern; den Dialog
 * dafür öffnet browserApiFetch selbst.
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
  onSaved: (connection: ClaudeConnection) => void;
}) {
  const t = useTranslations("claudeAccess.wizard");
  const tAccess = useTranslations("claudeAccess");
  const showToast = useToast();
  const editing = Boolean(connection);
  const [step, setStep] = useState<Step>("name");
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
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const firstRender = useRef(true);

  // Nur beim Öffnen zurücksetzen (bzw. mit der Verbindung vorbelegen, gekürzt auf die Vereinsgrenze);
  // ein neues `me` nach dem Speichern darf den Schritt «Fertig» nicht wieder auf Anfang setzen.
  const wasOpen = useRef(false);
  useEffect(() => {
    const opening = open && !wasOpen.current;
    wasOpen.current = open;
    if (!opening) return;
    setStep("name");
    setName(connection?.name ?? "");
    setExpiry(connection ? KEEP_EXPIRY : defaultExpiry(me.max_expiry_days, me.default_expiry_days));
    setConfig(connection ? clampConfig(connection.config, me) : emptyConfig());
    setConsent(false);
    firstRender.current = true;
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

  // Fokus auf die Überschrift des neuen Schritts (wird vorgelesen); nicht beim Öffnen, dort setzt Modal ihn
  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    headingRef.current?.focus();
  }, [step]);

  const areas = configAreas(config);
  const problems = configProblems(config);
  const nameLength = name.trim().length;
  const nameValid = nameLength !== 0 && nameLength <= NAME_MAX;
  const stepIndex = step === "done" ? STEPS.length : STEPS.indexOf(step);
  const canProceed =
    step === "name" ? nameValid : step === "areas" ? areas.length > 0 : step === "filters" ? problems.length === 0 : step === "summary" ? consent && !busy : true;

  function next(event?: FormEvent) {
    event?.preventDefault();
    if (!canProceed) return;
    if (step === "summary") {
      void save();
      return;
    }
    if (step === "done") {
      onClose();
      return;
    }
    setStep(STEPS[stepIndex + 1]);
  }

  function back() {
    if (stepIndex > 0 && step !== "done") setStep(STEPS[stepIndex - 1]);
  }

  async function save() {
    setBusy(true);
    try {
      const input = { name: name.trim(), config };
      const saved = connection
        ? await updateClaudeConnection(connection.id, expiry === KEEP_EXPIRY ? input : { ...input, expires_in_days: expiry })
        : await createClaudeConnection({ ...input, expires_in_days: expiry });
      onSaved(saved);
      if (connection) {
        showToast(t("toasts.updated", { name: saved.name }), "success");
        onClose();
      } else {
        showToast(t("toasts.created", { name: saved.name }), "success");
        setStep("done");
      }
    } catch (error) {
      showToast(apiErrorMessage(error, tAccess, "errors", t("toasts.failed")), "error");
    } finally {
      setBusy(false);
    }
  }

  function setArea(area: ClaudeArea, on: boolean) {
    setConfig((current) => toggleArea(current, area, on));
  }

  const title = editing ? t("titleEdit") : t("title");
  const primaryLabel =
    step === "summary" ? (editing ? t("actions.saveChanges") : t("actions.create")) : step === "done" ? t("actions.finish") : t("actions.next");

  const footer = (
    <div className="modal-actions claude-wizard-actions">
      {step !== "done" ? (
        <button type="button" className="button-ghost" onClick={onClose}>
          {t("actions.cancel")}
        </button>
      ) : null}
      {stepIndex > 0 && step !== "done" ? (
        <button type="button" className="button-secondary" onClick={back} disabled={busy}>
          {t("actions.back")}
        </button>
      ) : null}
      <button type="submit" form={FORM_ID} className="button-primary" disabled={!canProceed}>
        {primaryLabel}
      </button>
    </div>
  );

  return (
    <Modal open={open} title={title} onClose={onClose} size="wide" className="claude-wizard" footer={footer}>
      {step !== "done" ? (
        <ol className="claude-wizard-steps" aria-label={t("stepsLabel")}>
          {STEPS.map((item, index) => (
            <li
              key={item}
              className={index === stepIndex ? "claude-wizard-step claude-wizard-step-current" : index < stepIndex ? "claude-wizard-step claude-wizard-step-done" : "claude-wizard-step"}
              aria-current={index === stepIndex ? "step" : undefined}
            >
              <span className="claude-wizard-step-number" aria-hidden="true">{index + 1}</span>
              <span>{t(`steps.${item}`)}</span>
            </li>
          ))}
        </ol>
      ) : null}
      <form id={FORM_ID} className="claude-wizard-body" onSubmit={next} noValidate>
        <h3 ref={headingRef} tabIndex={-1} className="claude-wizard-heading">
          {step === "done" ? t("done.title") : t(`steps.${step}`)}
        </h3>

        {step === "name" ? (
          <div className="section-stack">
            <label className="field-stack">
              <span className="field-label">{t("name.label")}</span>
              <input value={name} maxLength={NAME_MAX} autoFocus onChange={(event) => setName(event.target.value)} />
              <span className="field-help">{t("name.help")}</span>
            </label>
            <label className="field-stack">
              <span className="field-label">{editing ? t("expiry.labelEdit") : t("expiry.label")}</span>
              <Select value={String(expiry)} onChange={(event) => setExpiry(Number(event.target.value))}>
                {editing ? <option value={String(KEEP_EXPIRY)}>{t("expiry.keep")}</option> : null}
                {expiryChoices(me.max_expiry_days).map((days) => (
                  <option key={days} value={String(days)}>
                    {t("expiry.days", { count: days })}
                  </option>
                ))}
              </Select>
              <span className="field-help">{t("expiry.help", { max: me.max_expiry_days })}</span>
            </label>
          </div>
        ) : null}

        {step === "areas" ? (
          <fieldset className="claude-area-choices">
            <legend className="field-help">{t("areas.help")}</legend>
            {me.areas_allowed.map((area) => (
              <label key={area} className="field-radio-option claude-area-choice">
                <input type="checkbox" checked={Boolean(config[area])} onChange={(event) => setArea(area, event.target.checked)} />
                <span className="claude-area-choice-text">
                  <strong>{tAccess(`areas.${area}`)}</strong>
                  <span className="field-help">{tAccess(`areaDescriptions.${area}`)}</span>
                </span>
              </label>
            ))}
            {areas.length === 0 ? <p className="muted">{t("areas.none")}</p> : null}
          </fieldset>
        ) : null}

        {step === "filters" ? (
          <div className="section-stack">
            {optionsFailed ? <StatusBanner tone="error" message={t("optionsFailed")} /> : null}
            {config.protocols ? (
              <ProtocolFilterEditor
                value={config.protocols}
                onChange={(protocols) => setConfig((current) => ({ ...current, protocols }))}
                templates={(options ?? EMPTY_OPTIONS).templates}
                forceMask={me.force_name_masking}
              />
            ) : null}
            {config.photos ? (
              <PhotoFilterEditor
                value={config.photos}
                onChange={(photos) => setConfig((current) => ({ ...current, photos }))}
                options={options ?? EMPTY_OPTIONS}
                originalsAllowed={me.allow_photo_originals}

                submissionNames={submissionNames}
              />
            ) : null}
            {config.files ? (
              <FileFilterEditor
                value={config.files}
                onChange={(files) => setConfig((current) => ({ ...current, files }))}
                options={options ?? EMPTY_OPTIONS}
                forceMask={me.force_name_masking}

                submissionNames={submissionNames}
              />
            ) : null}
            {config.submissions ? (
              <SubmissionFilterEditor
                value={config.submissions}
                onChange={(submissions) => setConfig((current) => ({ ...current, submissions }))}
                assignments={(options ?? EMPTY_OPTIONS).assignments ?? []}
                forceMask={me.force_name_masking}
              />
            ) : null}
            {config.todos ? (
              <TodoFilterEditor
                value={config.todos}
                onChange={(todos) => setConfig((current) => ({ ...current, todos }))}
                tags={(options ?? EMPTY_OPTIONS).todo_tags ?? []}
                forceMask={me.force_name_masking}
              />
            ) : null}
            {config.events ? (
              <EventFilterEditor
                value={config.events}
                onChange={(events) => setConfig((current) => ({ ...current, events }))}
                tags={(options ?? EMPTY_OPTIONS).event_tags ?? []}
                forceMask={me.force_name_masking}
              />
            ) : null}
          </div>
        ) : null}

        {step === "summary" ? (
          <div className="section-stack">
            <dl className="claude-summary-meta">
              <div>
                <dt>{t("name.label")}</dt>
                <dd>{name.trim()}</dd>
              </div>
              <div>
                <dt>{t("expiry.label")}</dt>
                <dd>{expiry === KEEP_EXPIRY ? t("expiry.keep") : t("expiry.days", { count: expiry })}</dd>
              </div>
            </dl>
            <ConfigSummaryList summary={summaryFromConfig(config, options)} />
            <ConnectionPreview config={config} />
            <StatusBanner tone="warning" message={t("notice")} />
            <label className="checkbox-row claude-consent-check">
              <input type="checkbox" checked={consent} onChange={(event) => setConsent(event.target.checked)} />
              <span>{t("consent")}</span>
            </label>
            {!editing ? <p className="field-help">{t("stepUpHint")}</p> : null}
          </div>
        ) : null}

        {step === "done" ? <ConnectorHowTo connectorUrl={me.connector_url} pending /> : null}
      </form>
    </Modal>
  );
}
