"use client";

import Link from "next/link";
import { FormEvent, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";

import { ExportGuide, FileField, LoginFields, ModeFields } from "./external-sources-dialogs";
import {
  ChoiceCard, closestInterval, SYNC_TIMEOUT_MS, useProviderName,
  type CampOption, type ErrorText, type ExternalProvider, type SyncResult,
} from "./external-sources-shared";

// Verbinden-Ablauf «Quelle verbinden» als Schritte (Design 2026-11-29). Heute gibt es nur eCamp;
// der Ablauf bekommt den Anbieter als Parameter, ein weiterer Anbieter bringt eigene Schritte mit.
//   Mit Anmeldung:   Weg › Anmeldung › Lager › Abgleich › Fertig
//   Programmdatei:   Weg › Programmdatei › Fertig

type Way = "login" | "file";
type StepKey = "way" | "login" | "camp" | "sync" | "file" | "done";
const STEPS: Record<Way, StepKey[]> = {
  login: ["way", "login", "camp", "sync", "done"],
  file: ["way", "file", "done"],
};
const MANUAL = "__manual__";

export function ConnectWizard({ provider, errorText, onClose, onCreated }: {
  provider: ExternalProvider; errorText: ErrorText; onClose: () => void; onCreated: (result: SyncResult) => void;
}) {
  const t = useTranslations("tenantSettings.externalSources");
  const providerName = useProviderName()(provider.key);
  const wayName = useId();
  const campName = useId();
  const formId = useId();
  const [way, setWay] = useState<Way>("login");
  const [step, setStep] = useState(0);
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [camps, setCamps] = useState<CampOption[] | null>(null);
  const [campChoice, setCampChoice] = useState<string>(MANUAL);
  const [campUrl, setCampUrl] = useState("");
  const [name, setName] = useState("");
  const [nameTouched, setNameTouched] = useState(false);
  const [mode, setMode] = useState<"once" | "stored">("once");
  const [consent, setConsent] = useState(false);
  const [interval, setInterval] = useState(closestInterval(provider.default_interval_minutes));
  const [files, setFiles] = useState<File[]>([]);
  const [result, setResult] = useState<SyncResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const steps = STEPS[way];
  const key = steps[step];
  const go = (next: number) => { setError(null); setStep(next); };

  function pickCamp(choice: string) {
    setCampChoice(choice);
    const camp = camps?.find((entry) => entry.external_id === choice);
    if (camp && !nameTouched) setName(camp.title);
  }

  async function loadCamps() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const list = (await browserApiFetch<CampOption[]>("/api/integrations/ecamp3/camps", {
        method: "POST", body: JSON.stringify({ identifier: identifier.trim(), password }), timeoutMs: SYNC_TIMEOUT_MS,
      })) ?? [];
      setCamps(list);
      const first = list[0];
      setCampChoice(first ? first.external_id : MANUAL);
      if (first && !nameTouched) setName(first.title);
      go(step + 1);
    } catch (caught) {
      setError(errorText(caught, t("addError")));
    } finally {
      setBusy(false);
    }
  }

  async function connect() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      let created: SyncResult;
      if (way === "file") {
        const body = new FormData();
        files.forEach((file) => body.append("files", file));
        if (campUrl.trim()) body.append("camp_url", campUrl.trim());
        if (name.trim()) body.append("display_name", name.trim());
        created = await browserApiFetch<SyncResult>("/api/integrations/connections/upload", { method: "POST", body, timeoutMs: SYNC_TIMEOUT_MS });
      } else {
        created = await browserApiFetch<SyncResult>("/api/integrations/connections", {
          method: "POST",
          timeoutMs: SYNC_TIMEOUT_MS,
          body: JSON.stringify({
            provider: provider.key, camp_url: campChoice === MANUAL ? campUrl.trim() : campChoice, identifier: identifier.trim(), password,
            auth_mode: mode, consent: mode === "stored" && consent, sync_interval_minutes: mode === "stored" ? interval : null,
            display_name: name.trim() || null,
          }),
        });
      }
      setPassword("");
      setResult(created);
      onCreated(created);
      setStep(steps.indexOf("done"));
    } catch (caught) {
      setError(errorText(caught, t("addError")));
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    if (key === "login") void loadCamps();
    else if (key === "sync" || key === "file") void connect();
    else if (key === "done") onClose();
    else go(step + 1);
  }

  const manualCampValid = campUrl.trim().length >= 12;
  const ready =
    key === "login" ? identifier.trim().length >= 3 && password.length > 0
      : key === "camp" ? (campChoice !== MANUAL || manualCampValid)
        : key === "sync" ? mode === "once" || consent
          : key === "file" ? files.length > 0
            : true;
  const submitLabel = key === "login" ? t("wizard.showCamps")
    : key === "sync" ? t("wizard.connectAndSync")
      : key === "file" ? t("wizard.readProgram")
        : key === "done" ? t("wizard.finish")
          : t("wizard.next");
  const stepLabel = (entry: StepKey) => t(`wizard.steps.${entry}`);

  return (
    <Modal
      open
      size="wide"
      className="external-sources-wizard"
      title={t("wizard.title", { provider: providerName })}
      description={t(`providers.${provider.key}.brings`)}
      onClose={onClose}
      /* Aktionen fest unten, damit «Weiter» bei langer Anleitung sichtbar bleibt */
      footer={
        <div className="modal-actions">
          {key === "done" ? (
            <Link className="button-secondary" href="/photos/activities">{t("openActivities")}</Link>
          ) : step === 0 ? (
            <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          ) : (
            <button type="button" className="button-ghost" onClick={() => go(step - 1)} disabled={busy}>{t("wizard.back")}</button>
          )}
          {key === "login" ? <span className="field-help external-sources-actions-note">{t("wizard.rateLimitNote")}</span> : null}
          {key === "sync" && mode === "stored" && !consent ? <span className="field-help external-sources-actions-note">{t("errors.consent_required")}</span> : null}
          <button type="submit" form={formId} className="button-primary" disabled={busy || !ready}>{busy ? t("working") : submitLabel}</button>
        </div>
      }
    >
      <form id={formId} className="section-stack" onSubmit={submit}>
        <ol className="wizard-steps external-sources-wizard-steps" aria-label={t("wizard.stepsLabel")}>
          {steps.map((entry, index) => (
            <li className="wizard-step" key={entry} aria-current={index === step ? "step" : undefined}>
              <span className={`wizard-step-dot${index === step ? " is-active" : ""}${index < step ? " is-done" : ""}`} aria-hidden="true">{index + 1}</span>
              <span className={`wizard-step-label${index === step ? " is-active" : ""}`}>
                <span className="visually-hidden">{t("wizard.stepOf", { step: index + 1, count: steps.length })} </span>
                {stepLabel(entry)}
              </span>
              {index < steps.length - 1 ? <span className={`wizard-step-line${index < step ? " is-done" : ""}`} aria-hidden="true" /> : null}
            </li>
          ))}
        </ol>

        {key === "way" ? (
          <fieldset className="external-sources-fieldset">
            <legend className="field-label">{t("wizard.wayLegend")}</legend>
            <div className="external-sources-choices external-sources-choices-row">
              <ChoiceCard
                name={wayName} checked={way === "login"} onSelect={() => setWay("login")}
                title={t("form.wayLogin")} description={t("wizard.wayLoginHint", { host: provider.host })} meta={t("recommended")}
              />
              <ChoiceCard name={wayName} checked={way === "file"} onSelect={() => setWay("file")} title={t("form.wayFile")} description={t("wizard.wayFileHint")} />
            </div>
          </fieldset>
        ) : null}

        {key === "login" ? (
          <>
            <LoginFields identifier={identifier} password={password} onIdentifier={setIdentifier} onPassword={setPassword} disabled={busy} autoFocus="identifier" />
            <div className="external-sources-callout">
              <strong>{t("wizard.noPasswordTitle")}</strong>
              <span>{t("wizard.noPasswordText")}</span>
              <button type="button" className="button-secondary" onClick={() => { setWay("file"); go(1); }} disabled={busy}>{t("wizard.switchToFile")}</button>
            </div>
          </>
        ) : null}

        {key === "camp" ? (
          <>
            <fieldset className="external-sources-fieldset" disabled={busy}>
              <legend className="field-label">{t("form.campSelect")}</legend>
              {camps && camps.length === 0 ? <p className="muted">{t("form.noCamps")}</p> : null}
              <div className="external-sources-choices">
                {(camps ?? []).map((camp) => (
                  <ChoiceCard
                    key={camp.external_id} name={campName} checked={campChoice === camp.external_id} onSelect={() => pickCamp(camp.external_id)}
                    title={camp.title} description={camp.url ?? undefined}
                  />
                ))}
                <ChoiceCard name={campName} checked={campChoice === MANUAL} onSelect={() => pickCamp(MANUAL)} title={t("wizard.campManual")} description={t("form.campUrlHint")} />
              </div>
            </fieldset>
            {campChoice === MANUAL ? (
              <label className="field-stack">
                <span className="field-label">{t("form.campUrl")}</span>
                <input
                  type="text" inputMode="url" value={campUrl} onChange={(event) => setCampUrl(event.target.value)}
                  placeholder={`https://${provider.host}/camps/…`} maxLength={500} required disabled={busy} autoFocus
                />
              </label>
            ) : null}
            <label className="field-stack">
              <span className="field-label">{t("wizard.nameInHocx")}</span>
              <input type="text" value={name} onChange={(event) => { setName(event.target.value); setNameTouched(true); }} maxLength={200} disabled={busy} />
            </label>
          </>
        ) : null}

        {key === "sync" ? (
          <ModeFields
            mode={mode} consent={consent} interval={interval} storedAvailable={provider.stored_available}
            onMode={setMode} onConsent={setConsent} onInterval={setInterval} disabled={busy}
          />
        ) : null}

        {key === "file" ? (
          <>
            <ExportGuide host={provider.host} campUrl={campUrl} onCampUrl={setCampUrl} disabled={busy} />
            <FileField onFiles={setFiles} disabled={busy} />
            <label className="field-stack">
              <span className="field-label">{t("wizard.nameInHocx")}</span>
              <input type="text" value={name} onChange={(event) => setName(event.target.value)} maxLength={200} disabled={busy} placeholder={t("wizard.namePlaceholder")} />
              <span className="field-help">{t("wizard.nameHint")}</span>
            </label>
          </>
        ) : null}

        {key === "done" && result ? (
          <>
            <section className="external-sources-kpis" aria-label={t("wizard.resultLabel")}>
              <StatTile label={t("wizard.newActivities")} value={result.created} />
              <StatTile label={t("wizard.source")} value={providerName} />
              <StatTile label={t("facts.photos")} value={result.connection.photo_count ?? 0} hint={t("wizard.photosHint")} />
            </section>
            <StatusBanner tone="success" message={t("wizard.doneText")} />
          </>
        ) : null}

        {error ? <StatusBanner tone="error" message={error} /> : null}
      </form>
    </Modal>
  );
}
