"use client";

import "@/app/styles/assistant-steps.css";

import Link from "next/link";
import { useId, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { ASSISTANT_API, ASSISTANT_DATA_AREAS, ASSISTANT_HISTORY_DAYS, type AssistantTenantSettings } from "@/lib/assistant/api";
import { resetAssistantStatusCache } from "@/lib/assistant/status";

const PRIVACY = ["0", "1", "2", "3"] as const;
const REASONS = ["not_configured", "platform_off", "feature_not_booked", "not_in_pilot"] as const;

/** Kopf eines Schritts (Design 1.18): Nummer, Titel, Zustand. Jeder Schritt baut auf dem vorigen auf. */
function StepHead({ id, number, title, badge }: { id: string; number: number; title: string; badge?: ReactNode }) {
  return (
    <header className="assistant-step-head">
      <span className="assistant-step-number" aria-hidden="true">{number}</span>
      <h2 id={id} className="section-title">{title}</h2>
      {badge}
    </header>
  );
}

/** Opt-in der Organisation für den KI-Assistenten (Standard aus). */
export function TenantAssistantSettings({ initialSettings }: { initialSettings: AssistantTenantSettings }) {
  const t = useTranslations("assistant.settings");
  const showToast = useToast();
  const [settings, setSettings] = useState(initialSettings);
  const [enabled, setEnabled] = useState(initialSettings.enabled);
  const [acknowledged, setAcknowledged] = useState(false);
  const [saving, setSaving] = useState(false);
  const reason = REASONS.find((key) => key === settings.offer_reason);
  const blocked = Boolean(settings.offer_reason) && !settings.enabled;
  const needsAck = enabled && !settings.enabled;

  async function save() {
    setSaving(true);
    try {
      const next = await browserApiFetch<AssistantTenantSettings>(ASSISTANT_API.tenant, {
        method: "PUT",
        body: JSON.stringify({ enabled, acknowledged }),
      });
      setSettings(next);
      setEnabled(next.enabled);
      setAcknowledged(false);
      resetAssistantStatusCache();
      showToast(next.enabled && !settings.enabled ? t("enabledSaved") : t("saved"), "success");
    } catch (error) {
      showToast(error instanceof ApiError && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  function discard() {
    setEnabled(settings.enabled);
    setAcknowledged(false);
  }

  const ackErrorId = useId();
  return (
    <div className="section-stack assistant-steps-page">
      {reason ? <StatusBanner tone="info" message={t(`reasons.${reason}`)} /> : null}
      {settings.paused ? <StatusBanner tone="warning" message={t("paused")} /> : null}
      <p className="muted">{t("stepsIntro")}</p>
      <section className="card section-stack assistant-step" aria-labelledby="assistant-step-1" data-search-anchor="assistant-enable">
        <StepHead
          id="assistant-step-1"
          number={1}
          title={t("step1Title")}
          badge={settings.enabled ? <Badge variant="success" dot>{t("statusOn")}</Badge> : <Badge variant="neutral">{settings.offer_reason === "feature_not_booked" ? t("statusNotBooked") : t("statusOff")}</Badge>}
        />
        <Switch checked={enabled} onChange={setEnabled} label={t("switchLabel")} help={t("switchHelp")} disabled={blocked || saving} />
        <ul className="prose">
          {PRIVACY.map((key) => (
            <li key={key}>{t(`privacy.${key}`)}</li>
          ))}
        </ul>
        {needsAck ? (
          <div className="field-stack">
            <label className="switch-row">
              <input type="checkbox" checked={acknowledged} aria-describedby={acknowledged ? undefined : ackErrorId} onChange={(event) => setAcknowledged(event.target.checked)} />
              <span>{t("ack")}</span>
            </label>
            {!acknowledged ? <span id={ackErrorId} className="field-error">{t("ackRequired")}</span> : null}
          </div>
        ) : null}
        <div>
          <button type="button" className="button-primary" onClick={() => void save()} disabled={saving || blocked || enabled === settings.enabled || (needsAck && !acknowledged)}>
            {t("save")}
          </button>
          {enabled !== settings.enabled || acknowledged ? (
            <button type="button" className="button-ghost" onClick={discard} disabled={saving}>{t("discard")}</button>
          ) : null}
        </div>
      </section>
      {settings.data ? <TenantAssistantData settings={settings} onSaved={setSettings} parentEnabled={settings.enabled} /> : null}
      {settings.import ? <TenantAssistantImport settings={settings} onSaved={setSettings} parentEnabled={settings.enabled} /> : null}
      {settings.enabled || settings.usage.used > 0 ? (
        <p className="muted">
          {settings.enabled && settings.usage.quota > 0 ? <span className="num">{t("usage.bar", { used: settings.usage.used, quota: settings.usage.quota })} · </span> : null}
          {/* B2 (1.17): Verbrauch, Pakete und «Paket anfragen» stehen unter Abo & Nutzung › Assistent */}
          <Link href="/tenant-settings/abo?tab=assistant">{t("usageMoved")}</Link>
        </p>
      ) : null}
    </div>
  );
}

const DATA_PRIVACY = ["0", "1", "2", "3", "4"] as const;
const DATA_REASONS = ["platform_off", "not_in_pilot", "assistant_disabled", "not_configured", "feature_not_booked"] as const;
const DATA_ERRORS: Record<string, "ackRequired" | "confidentialAckRequired" | "areasRequired" | "unavailable"> = {
  assistant_ack_required: "ackRequired",
  assistant_confidential_ack_required: "confidentialAckRequired",
  assistant_data_areas_required: "areasRequired",
  assistant_unavailable: "unavailable",
};

/**
 * Schritt 2 «Fragen zu euren Daten» (Standard aus, Bereiche) und Schritt 3 «Vertrauliche Inhalte»
 * (vertraulich mit Bestätigung je Frage, Fragen zu Finanzzahlen, Verlauf) der gestuften Einstellung
 * (1.18). Jeder Schritt baut auf dem vorigen auf: Daten brauchen Schritt 1, vertraulich und
 * Finanzzahlen brauchen Daten. Jede Einschaltung braucht ihre eigene Bestätigung.
 */
function TenantAssistantData({ settings, onSaved, parentEnabled }: { settings: AssistantTenantSettings; onSaved: (next: AssistantTenantSettings) => void; parentEnabled: boolean }) {
  const t = useTranslations("assistant.settings.data");
  const showToast = useToast();
  const data = settings.data;
  const [enabled, setEnabled] = useState(data.enabled);
  const [areas, setAreas] = useState<string[]>(data.enabled ? data.areas : data.areas.length > 0 ? data.areas : data.all_areas);
  const [confidential, setConfidential] = useState(data.confidential);
  const [finance, setFinance] = useState(data.finance);
  const [acknowledged, setAcknowledged] = useState(false);
  const [confidentialAcknowledged, setConfidentialAcknowledged] = useState(false);
  const [saving, setSaving] = useState(false);
  const reason = DATA_REASONS.find((key) => key === data.offer_reason);
  const blocked = (Boolean(data.offer_reason) && !data.enabled) || !parentEnabled;
  const knownAreas = ASSISTANT_DATA_AREAS.filter((area) => data.all_areas.includes(area));
  const needsAck = enabled && !data.enabled;
  const needsConfidentialAck = enabled && confidential && !data.confidential;
  const areasMissing = enabled && areas.length === 0;
  const sameAreas = areas.length === data.areas.length && areas.every((area) => data.areas.includes(area));
  const dirty = enabled !== data.enabled || confidential !== data.confidential || finance !== data.finance || (enabled && !sameAreas);
  const areasErrorId = "assistant-data-areas-error";
  const ackErrorId = useId();
  const confidentialAckErrorId = useId();
  const locked = !parentEnabled;
  const step2Banner = locked ? (
    <p className="muted">{t("needsStep1")}</p>
  ) : reason ? (
    <StatusBanner tone="info" message={t(`reasons.${reason}`)} />
  ) : null;

  function toggleEnabled(next: boolean) {
    setEnabled(next);
    if (!next) {
      setConfidential(false);
      setFinance(false);
    }
  }

  function toggleConfidential(next: boolean) {
    setConfidential(next);
    if (!next) setFinance(false);
  }

  function toggleArea(area: string, checked: boolean) {
    setAreas((current) => (checked ? [...current.filter((item) => item !== area), area] : current.filter((item) => item !== area)));
  }

  async function save() {
    setSaving(true);
    try {
      const next = await browserApiFetch<AssistantTenantSettings>(ASSISTANT_API.tenantData, {
        method: "PUT",
        body: JSON.stringify({
          enabled,
          areas: enabled ? areas : data.areas,
          confidential: enabled && confidential,
          finance: enabled && confidential && finance,
          acknowledged,
          confidential_acknowledged: confidentialAcknowledged,
        }),
      });
      onSaved(next);
      setEnabled(next.data.enabled);
      setAreas(next.data.enabled ? next.data.areas : next.data.areas.length > 0 ? next.data.areas : next.data.all_areas);
      setConfidential(next.data.confidential);
      setFinance(next.data.finance);
      setAcknowledged(false);
      setConfidentialAcknowledged(false);
      resetAssistantStatusCache();
      showToast(t("saved"), "success");
    } catch (error) {
      const code = error instanceof ApiError ? (error.detail as { code?: string } | undefined)?.code : undefined;
      const known = code ? DATA_ERRORS[code] : undefined;
      showToast(known ? t(`errors.${known}`) : error instanceof ApiError && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      {/* Schritt 2: Fragen zu euren Daten. Ohne Schritt 1 bleibt der Schritt sichtbar, aber ausgegraut. */}
      <section className={`card section-stack assistant-step${locked ? " assistant-step-locked" : ""}`} aria-labelledby="assistant-data-title" data-search-anchor="assistant-data">
        <StepHead
          id="assistant-data-title"
          number={2}
          title={t("title")}
          badge={!data.enabled ? <Badge variant="neutral">{t("defaultOff")}</Badge> : undefined}
        />
        {step2Banner}
        <Switch checked={enabled} onChange={toggleEnabled} label={t("switchLabel")} help={t("switchHelp")} disabled={blocked || saving} />
        {/* Ohne Schritt 1 bleibt der Schritt kurz (nur Schalter + Hinweis); Details erst mit Schritt 1. */}
        {locked ? null : (
          <>
            <ul className="prose">
              {DATA_PRIVACY.map((key) => (
                <li key={key}>{t(`privacy.${key}`)}</li>
              ))}
            </ul>
            {needsAck ? (
              <div className="field-stack">
                <label className="switch-row">
                  <input type="checkbox" checked={acknowledged} aria-describedby={acknowledged ? undefined : ackErrorId} onChange={(event) => setAcknowledged(event.target.checked)} />
                  <span>{t("ack")}</span>
                </label>
                {!acknowledged ? <span id={ackErrorId} className="field-error">{t("errors.ackRequired")}</span> : null}
              </div>
            ) : null}
            <fieldset className="fieldset-plain section-stack" disabled={!enabled || saving} aria-describedby={areasMissing ? areasErrorId : undefined}>
              <legend className="field-label">{t("areasLabel")}</legend>
              {knownAreas.map((area) => (
                <label key={area} className="switch-row">
                  <input type="checkbox" checked={areas.includes(area)} onChange={(event) => toggleArea(area, event.target.checked)} />
                  <span>{t(`areas.${area}`)}</span>
                </label>
              ))}
              <span className="field-help">{t("areasHelp")}</span>
              {areasMissing ? <span id={areasErrorId} className="field-error">{t("errors.areasRequired")}</span> : null}
            </fieldset>
          </>
        )}
      </section>
      {/* Schritt 3: Vertrauliche Inhalte (inkl. Fragen zu Finanzzahlen) und Verlauf. */}
      <section className={`card section-stack assistant-step${locked ? " assistant-step-locked" : ""}`} aria-labelledby="assistant-confidential-title" data-search-anchor="assistant-confidential">
        <StepHead
          id="assistant-confidential-title"
          number={3}
          title={t("confidentialTitle")}
          badge={!data.confidential ? <Badge variant="neutral">{t("defaultOff")}</Badge> : undefined}
        />
        <Switch
          checked={confidential}
          onChange={toggleConfidential}
          label={t("confidentialLabel")}
          help={enabled ? t("confidentialSub") : t("confidentialNeedsData")}
          disabled={!enabled || blocked || saving}
        />
        {enabled ? <p className="muted">{t("confidentialNote")}</p> : null}
        {needsConfidentialAck ? (
          <div className="field-stack">
            <label className="switch-row">
              <input
                type="checkbox"
                checked={confidentialAcknowledged}
                aria-describedby={confidentialAcknowledged ? undefined : confidentialAckErrorId}
                onChange={(event) => setConfidentialAcknowledged(event.target.checked)}
              />
              <span>{t("confidentialAck")}</span>
            </label>
            {!confidentialAcknowledged ? <span id={confidentialAckErrorId} className="field-error">{t("errors.confidentialAckRequired")}</span> : null}
          </div>
        ) : null}
        {/* Fragen zu Finanzzahlen (1.18): nur zusammen mit vertraulich; das Datenwerkzeug kommt separat. */}
        <Switch
          checked={finance}
          onChange={setFinance}
          label={t("financeLabel")}
          help={confidential ? t("financeHelp") : t("financeNeedsConfidential")}
          disabled={!enabled || !confidential || blocked || saving}
        />
        <div>
          <button
            type="button"
            className="button-primary"
            onClick={() => void save()}
            disabled={saving || blocked || !dirty || areasMissing || (needsAck && !acknowledged) || (needsConfidentialAck && !confidentialAcknowledged)}
          >
            {t("save")}
          </button>
        </div>
        <TenantAssistantHistory settings={settings} onSaved={onSaved} />
      </section>
    </>
  );
}

/**
 * Verlauf (1.17, Entscheid 14.12.): Standard «Kein Verlauf»; die Organisation kann 7 oder 30 Tage
 * wählen (höchstens die Obergrenze der Plattform). Nur die Person selbst sieht ihren Verlauf. Kürzer
 * stellen oder ausschalten löscht sofort, was ausserhalb der neuen Frist liegt.
 */
function TenantAssistantHistory({ settings, onSaved }: { settings: AssistantTenantSettings; onSaved: (next: AssistantTenantSettings) => void }) {
  const t = useTranslations("assistant.settings.history");
  const showToast = useToast();
  const saved = String(settings.history.days);
  const [days, setDays] = useState(saved);
  const [saving, setSaving] = useState(false);
  const shortening = Number(days) < settings.history.days;

  async function save() {
    setSaving(true);
    try {
      const next = await browserApiFetch<AssistantTenantSettings>(ASSISTANT_API.tenantHistory, {
        method: "PUT",
        body: JSON.stringify({ days: Number(days) }),
      });
      onSaved(next);
      setDays(String(next.history.days));
      resetAssistantStatusCache();
      showToast(t("saved"), "success");
    } catch (error) {
      showToast(error instanceof ApiError && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="section-stack assistant-substep" role="group" aria-labelledby="assistant-history-settings-title" data-search-anchor="assistant-history">
      <h3 id="assistant-history-settings-title" className="assistant-substep-title">{t("title")}</h3>
      <p className="muted">{t("intro")}</p>
      <SegmentedControl
        aria-labelledby="assistant-history-settings-title"
        options={ASSISTANT_HISTORY_DAYS.map((value) => ({
          value: String(value),
          label: value === 0 ? t("off") : t("days", { days: value }),
          disabled: value > settings.history.max_days || saving,
        }))}
        value={days}
        onChange={setDays}
      />
      <ul className="prose">
        <li>{t("privacy.0")}</li>
        <li>{t("privacy.1")}</li>
        <li>{t("privacy.2")}</li>
      </ul>
      {settings.history.max_days < 30 ? <p className="muted">{t("platformMax", { days: settings.history.max_days })}</p> : null}
      {shortening ? <StatusBanner tone="warning" message={t("shortening")} /> : null}
      <div>
        <button type="button" className="button-primary" onClick={() => void save()} disabled={saving || days === saved}>
          {t("save")}
        </button>
      </div>
    </div>
  );
}

/**
 * Importe über den Assistenten (1.19 I4, Brief 109, Entscheid E4): Standard aus. Die Person gibt dem Assistenten
 * eine Datei, ein Foto oder einen Text; hocX deutet ihn hier, ohne KI und ohne Kontingent. Angelegt wird erst
 * nach ihrer Bestätigung über den normalen Termin-Import, mit ihrem Recht «Termine bearbeiten».
 */
function TenantAssistantImport({
  settings,
  onSaved,
  parentEnabled,
}: {
  settings: AssistantTenantSettings;
  onSaved: (next: AssistantTenantSettings) => void;
  parentEnabled: boolean;
}) {
  const t = useTranslations("assistant.settings.import");
  const showToast = useToast();
  const confirm = useConfirm();
  const [saving, setSaving] = useState(false);
  const enabled = Boolean(settings.import?.enabled);
  const aiEnabled = Boolean(settings.import?.ai_enabled);
  const aiReason = settings.import?.ai_offer_reason ?? null;
  const locked = !parentEnabled && !enabled;
  const provider = settings.provider ?? t("ai.providerFallback");

  async function save(next: { enabled: boolean; ai_enabled?: boolean; ai_acknowledged?: boolean }) {
    setSaving(true);
    try {
      const saved = await browserApiFetch<AssistantTenantSettings>(ASSISTANT_API.tenantImport, { method: "PUT", body: JSON.stringify(next) });
      onSaved(saved);
      resetAssistantStatusCache();
      showToast(t("saved"), "success");
    } catch (error) {
      showToast(error instanceof ApiError && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  // 1.19 I5: Einschalten der KI-Deutung schickt künftig Spaltenprofile und pseudonymisierten Text hinaus - Hinweis bestätigen
  async function toggleAi(next: boolean) {
    if (next) {
      const ok = await confirm({ title: t("ai.confirmTitle"), message: t("ai.confirmMessage", { provider }), confirmLabel: t("ai.confirmAction") });
      if (!ok) return;
    }
    await save({ enabled, ai_enabled: next, ai_acknowledged: next });
  }

  return (
    <section className={`card section-stack assistant-step${locked ? " assistant-step-locked" : ""}`} aria-labelledby="assistant-import-title" data-search-anchor="assistant-import">
      <header className="assistant-step-head">
        <h2 id="assistant-import-title" className="section-title">{t("title")}</h2>
        {enabled ? <Badge variant="success" dot>{t("on")}</Badge> : <Badge variant="neutral">{t("off")}</Badge>}
      </header>
      {locked ? <p className="muted">{t("locked")}</p> : null}
      <Switch checked={enabled} onChange={(next) => void save({ enabled: next })} label={t("switchLabel")} help={t("switchHelp")} disabled={locked || saving} />
      <ul className="prose">
        <li>{t("points.0")}</li>
        <li>{t("points.1")}</li>
        <li>{t("points.2")}</li>
      </ul>
      <div className="section-stack" data-search-anchor="assistant-import-ai">
        <Switch
          checked={aiEnabled}
          onChange={(next) => void toggleAi(next)}
          label={t("ai.switchLabel")}
          help={aiReason && !aiEnabled ? t(`ai.reasons.${aiReason === "not_in_pilot" || aiReason === "feature_not_booked" ? aiReason : "platform_off"}`) : t("ai.switchHelp")}
          disabled={!enabled || saving || (Boolean(aiReason) && !aiEnabled)}
        />
        <ul className="prose">
          <li>{t("ai.points.0")}</li>
          <li>{t("ai.points.1")}</li>
          <li>{t("ai.points.2", { provider })}</li>
          <li>{t("ai.points.3", { count: settings.import?.ai_tariff ?? 0 })}</li>
        </ul>
      </div>
      <div className="section-stack">
        <span className="field-label">{t("targets")}</span>
        <div className="status-row">
          <Badge variant="success">{t("targetEvents")}</Badge>
          <Badge variant="neutral">{t("targetLists")} · {t("later")}</Badge>
          <Badge variant="neutral">{t("targetMembers")} · {t("later")}</Badge>
        </div>
      </div>
    </section>
  );
}
