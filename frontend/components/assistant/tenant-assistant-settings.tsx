"use client";

import "@/app/styles/assistant-steps.css";

import Link from "next/link";
import { useId, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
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
      <section className="card section-stack assistant-step" aria-labelledby="assistant-step-1">
        <StepHead
          id="assistant-step-1"
          number={1}
          title={t("step1Title")}
          badge={settings.enabled ? <Badge variant="success" dot>{t("statusOn")}</Badge> : <Badge variant="neutral">{settings.offer_reason === "feature_not_booked" ? t("statusNotBooked") : t("statusOff")}</Badge>}
        />
        <Switch checked={enabled} onChange={setEnabled} label={t("switchLabel")} help={t("switchHelp")} disabled={blocked || saving} />
        <div className="section-stack">
          <strong>{t("privacyTitle")}</strong>
          <ul className="prose">
            {PRIVACY.map((key) => (
              <li key={key}><strong>{t(`privacyTitles.${key}`)}</strong> {t(`privacy.${key}`, { provider: settings.provider ?? "none" })}</li>
            ))}
          </ul>
        </div>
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
      {settings.history ? <TenantAssistantHistory settings={settings} onSaved={setSettings} /> : null}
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
 * A2 (1.17): zweites Opt-in «Fragen zu euren Daten» (Standard aus), Bereiche einzeln und separat
 * «vertrauliche Inhalte mit Bestätigung je Frage». Jede Einschaltung braucht ihre eigene Bestätigung.
 */
function TenantAssistantData({ settings, onSaved, parentEnabled }: { settings: AssistantTenantSettings; onSaved: (next: AssistantTenantSettings) => void; parentEnabled: boolean }) {
  const t = useTranslations("assistant.settings.data");
  const showToast = useToast();
  const data = settings.data;
  const [enabled, setEnabled] = useState(data.enabled);
  const [areas, setAreas] = useState<string[]>(data.enabled ? data.areas : data.areas.length > 0 ? data.areas : data.all_areas);
  const [confidential, setConfidential] = useState(data.confidential);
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
  const dirty = enabled !== data.enabled || confidential !== data.confidential || (enabled && !sameAreas);
  const areasErrorId = "assistant-data-areas-error";
  const ackErrorId = useId();
  const confidentialAckErrorId = useId();
  // Neue Fassung «KI-Assistent Einstellung»: Fragen zu Daten sind optional, bis «Einrichten» gewählt ist
  const [setup, setSetup] = useState(data.enabled);

  function toggleEnabled(next: boolean) {
    setEnabled(next);
    if (!next) setConfidential(false);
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
          acknowledged,
          confidential_acknowledged: confidentialAcknowledged,
        }),
      });
      onSaved(next);
      setEnabled(next.data.enabled);
      setAreas(next.data.enabled ? next.data.areas : next.data.areas.length > 0 ? next.data.areas : next.data.all_areas);
      setConfidential(next.data.confidential);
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

  // Ohne Schritt 1 bleibt der Schritt sichtbar, aber ausgegraut mit Grund (statt ausgeblendet)
  if (!parentEnabled) {
    return (
      <section className="card section-stack assistant-step assistant-step-locked" aria-labelledby="assistant-data-title">
        <StepHead id="assistant-data-title" number={2} title={t("title")} badge={<Badge variant="neutral">{t("defaultOff")}</Badge>} />
        <p className="muted">{t("needsStep1")}</p>
        <Switch checked={false} onChange={() => undefined} label={t("switchLabel")} help={t("switchHelp")} disabled />
      </section>
    );
  }

  if (!setup) {
    return (
      <section className="card section-stack assistant-step" aria-labelledby="assistant-data-title">
        <StepHead id="assistant-data-title" number={2} title={t("title")} badge={<Badge variant="neutral">{t("defaultOff")}</Badge>} />
        <p className="muted">{t("teaser")}</p>
        <div>
          <button type="button" className="button-secondary" onClick={() => setSetup(true)}>{t("setup")}</button>
        </div>
      </section>
    );
  }

  return (
    <section className="card section-stack assistant-step" aria-labelledby="assistant-data-title">
      <StepHead
        id="assistant-data-title"
        number={2}
        title={t("title")}
        badge={!data.enabled ? <Badge variant="neutral">{t("defaultOff")}</Badge> : undefined}
      />
      <p className="muted">{t("intro")}</p>
      {reason ? <StatusBanner tone="info" message={t(`reasons.${reason}`)} /> : null}
      <Switch checked={enabled} onChange={toggleEnabled} label={t("switchLabel")} help={t("switchHelp")} disabled={blocked || saving} />
      <div className="section-stack">
        <strong>{t("privacyTitle")}</strong>
        <ul className="prose">
          {DATA_PRIVACY.map((key) => (
            <li key={key}>{t(`privacy.${key}`, { provider: settings.provider ?? "none" })}</li>
          ))}
        </ul>
      </div>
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
      <div className="section-stack assistant-substep" role="group" aria-labelledby="assistant-confidential-title">
        <h3 id="assistant-confidential-title" className="assistant-substep-title">
          <span className="assistant-step-number assistant-step-number-small" aria-hidden="true">3</span>
          {t("confidentialTitle")}
        </h3>
        <Switch
          checked={confidential}
          onChange={setConfidential}
          label={t("confidentialLabel")}
          help={enabled ? t("confidentialHelp") : t("confidentialNeedsData")}
          disabled={!enabled || blocked || saving}
        />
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
      </div>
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
    </section>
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
    <section className="card section-stack" aria-labelledby="assistant-history-settings-title">
      <h2 id="assistant-history-settings-title" className="section-title">{t("title")}</h2>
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
    </section>
  );
}
