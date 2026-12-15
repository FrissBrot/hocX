"use client";

import Link from "next/link";
import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { ASSISTANT_API, ASSISTANT_DATA_AREAS, ASSISTANT_HISTORY_DAYS, type AssistantTenantSettings } from "@/lib/assistant/api";
import { resetAssistantStatusCache } from "@/lib/assistant/status";
import { formatInteger } from "@/lib/utils/format";

const PRIVACY = ["0", "1", "2", "3"] as const;
const REASONS = ["not_configured", "platform_off", "feature_not_booked", "not_in_pilot"] as const;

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
      showToast(t("saved"), "success");
    } catch (error) {
      showToast(error instanceof ApiError && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="section-stack">
      {reason ? <StatusBanner tone="info" message={t(`reasons.${reason}`)} /> : null}
      {settings.paused ? <StatusBanner tone="warning" message={t("paused")} /> : null}
      <Switch checked={enabled} onChange={setEnabled} label={t("switchLabel")} disabled={blocked || saving} />
      <div className="section-stack">
        <strong>{t("privacyTitle")}</strong>
        <ul className="prose">
          {PRIVACY.map((key) => (
            <li key={key}>{t(`privacy.${key}`, { provider: settings.provider ?? "none" })}</li>
          ))}
        </ul>
      </div>
      {needsAck ? (
        <label className="switch-row">
          <input type="checkbox" checked={acknowledged} onChange={(event) => setAcknowledged(event.target.checked)} />
          <span>{t("ack")}</span>
        </label>
      ) : null}
      <div>
        <button type="button" className="button-primary" onClick={() => void save()} disabled={saving || blocked || enabled === settings.enabled || (needsAck && !acknowledged)}>
          {t("save")}
        </button>
      </div>
      {settings.data ? <TenantAssistantData settings={settings} onSaved={setSettings} /> : null}
      {settings.history ? <TenantAssistantHistory settings={settings} onSaved={setSettings} /> : null}
      {settings.enabled || settings.usage.used > 0 ? (
        <p className="muted">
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
function TenantAssistantData({ settings, onSaved }: { settings: AssistantTenantSettings; onSaved: (next: AssistantTenantSettings) => void }) {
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
  const blocked = Boolean(data.offer_reason) && !data.enabled;
  const knownAreas = ASSISTANT_DATA_AREAS.filter((area) => data.all_areas.includes(area));
  const needsAck = enabled && !data.enabled;
  const needsConfidentialAck = enabled && confidential && !data.confidential;
  const areasMissing = enabled && areas.length === 0;
  const sameAreas = areas.length === data.areas.length && areas.every((area) => data.areas.includes(area));
  const dirty = enabled !== data.enabled || confidential !== data.confidential || (enabled && !sameAreas);
  const areasErrorId = "assistant-data-areas-error";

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

  return (
    <section className="card section-stack" aria-labelledby="assistant-data-title">
      <h2 id="assistant-data-title" className="section-title">{t("title")}</h2>
      <p className="muted">{t("intro")}</p>
      {reason ? <StatusBanner tone="info" message={t(`reasons.${reason}`)} /> : null}
      <div className="section-stack">
        <strong>{t("privacyTitle")}</strong>
        <ul className="prose">
          {DATA_PRIVACY.map((key) => (
            <li key={key}>{t(`privacy.${key}`, { provider: settings.provider ?? "none" })}</li>
          ))}
        </ul>
      </div>
      <Switch checked={enabled} onChange={toggleEnabled} label={t("switchLabel")} disabled={blocked || saving} />
      {needsAck ? (
        <label className="switch-row">
          <input type="checkbox" checked={acknowledged} onChange={(event) => setAcknowledged(event.target.checked)} />
          <span>{t("ack")}</span>
        </label>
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
      <div className="section-stack">
        <Switch
          checked={confidential}
          onChange={setConfidential}
          label={t("confidentialLabel")}
          help={enabled ? t("confidentialHelp") : t("confidentialNeedsData")}
          disabled={!enabled || blocked || saving}
        />
        {needsConfidentialAck ? (
          <label className="switch-row">
            <input type="checkbox" checked={confidentialAcknowledged} onChange={(event) => setConfidentialAcknowledged(event.target.checked)} />
            <span>{t("confidentialAck")}</span>
          </label>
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

/**
 * Verbrauch und Rest in «Fragen» (B1), seit B2 (1.17) im Reiter Abo & Nutzung › Assistent mit
 * Zusammensetzung (Abo + Pakete). Nur Zahlen der Organisation, keine Aufschlüsselung je Person.
 */
export function TenantAssistantUsage({ settings }: { settings: AssistantTenantSettings }) {
  const t = useTranslations("assistant.settings.usage");
  const locale = useLocale();
  const n = (value: number) => formatInteger(value, locale);
  const usage = settings.usage;
  const monthLabel = (iso: string) => new Intl.DateTimeFormat(locale, { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(`${iso}T00:00:00Z`));
  const hasQuota = usage.quota !== 0;
  const empty = hasQuota && usage.remaining < settings.tariffs.S;
  const share = hasQuota ? (usage.used + usage.reserved) / usage.quota : 0;

  return (
    <section className="section-stack" aria-labelledby="assistant-usage-title">
      <h2 id="assistant-usage-title" className="section-title">{t("title", { month: monthLabel(usage.month) })}</h2>
      {usage.limit_reached ? (
        <StatusBanner tone="warning" message={t("limitReached")} />
      ) : usage.quota === 0 ? (
        <StatusBanner tone="info" message={t("noQuota", { limit: settings.help_per_day })} />
      ) : empty ? (
        <StatusBanner tone="warning" message={t("empty", { limit: settings.help_per_day })} />
      ) : share >= 0.8 ? (
        <StatusBanner tone="info" message={t("nearlyEmpty", { remaining: usage.remaining, quota: usage.quota })} />
      ) : null}
      {hasQuota ? (
        <>
          <progress className="assistant-usage-meter" max={usage.quota} value={Math.min(usage.used + usage.reserved, usage.quota)} aria-label={t("meterLabel")} />
          <p className="num">{t("bar", { used: usage.used, quota: usage.quota })}</p>
        </>
      ) : null}
      <section className="assistant-usage-kpis" aria-label={t("kpiLabel")}>
        <StatTile label={t("used")} value={n(usage.used)} />
        <StatTile label={t("remaining")} value={n(usage.remaining)} />
        <StatTile label={t("help")} value={n(usage.questions.help)} />
        <StatTile label={t("data")} value={n(usage.questions.data)} />
        <StatTile label={t("deep")} value={n(usage.questions.deep)} />
      </section>
      <p className="muted">{t("tariffs", { help: settings.tariffs.S, data: settings.tariffs.M, deep: settings.tariffs.L })}</p>
      {usage.composition ? (
        <>
          <DataToolbar title={t("compositionTitle")} />
          <DataTable density="compact" columns={[t("compositionSource"), { key: "qty", label: t("compositionQuantity"), numeric: true },
            { key: "sum", label: t("compositionSum"), numeric: true }]}>
            <tr>
              <td>{t("compositionPlan")}</td>
              <td className="num num-end">–</td>
              <td className="num num-end">{n(usage.composition.plan)}</td>
            </tr>
            {usage.composition.packages.map((item) => (
              <tr key={item.code}>
                <td>{t("compositionPackage", { name: item.name, credits: item.credits })}</td>
                <td className="num num-end">{n(item.quantity)}</td>
                <td className="num num-end">{n(item.credits * item.quantity)}</td>
              </tr>
            ))}
            <tr>
              <td><strong>{t("compositionTotal")}</strong></td>
              <td className="num num-end" />
              <td className="num num-end"><strong>{n(usage.quota)}</strong></td>
            </tr>
          </DataTable>
        </>
      ) : null}
      {usage.questions.free > 0 ? <p className="muted">{t("free", { count: usage.questions.free })}</p> : null}
      <DataToolbar title={t("historyTitle")} />
      <DataTable
        density="compact"
        columns={[t("month"), { key: "used", label: t("used"), numeric: true }, { key: "questions", label: t("questions"), numeric: true }]}
      >
        {usage.history.slice().reverse().map((row) => (
          <tr key={row.month}>
            <td>{monthLabel(row.month)}</td>
            <td className="num num-end">{n(row.used)}</td>
            <td className="num num-end">{n(row.questions)}</td>
          </tr>
        ))}
      </DataTable>
      <p className="muted assistant-small">{t("privacy")}</p>
    </section>
  );
}
