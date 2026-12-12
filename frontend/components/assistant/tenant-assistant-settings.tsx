"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { ASSISTANT_API, type AssistantTenantSettings } from "@/lib/assistant/api";
import { resetAssistantStatusCache } from "@/lib/assistant/status";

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
    </div>
  );
}
