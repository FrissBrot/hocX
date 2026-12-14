"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { ASSISTANT_API, type AssistantTenantSettings } from "@/lib/assistant/api";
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
      {settings.enabled || settings.usage.used > 0 ? <TenantAssistantUsage settings={settings} /> : null}
    </div>
  );
}


/** Verbrauch und Rest in «Fragen» (B1). Nur Zahlen der Organisation, keine Aufschlüsselung je Person. */
function TenantAssistantUsage({ settings }: { settings: AssistantTenantSettings }) {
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
