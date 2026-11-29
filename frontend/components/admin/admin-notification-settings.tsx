"use client";

import { FormEvent, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AdminCallout } from "@/components/admin/admin-callout";
import { CopyField } from "@/components/ui/copy-field";
import { DataToolbar } from "@/components/ui/data-table";
import { HelpPopover } from "@/components/ui/help-popover";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";
import type { NotificationSettings, NotificationSettingsWrite, NotificationTestResult } from "@/types/api";

type FormState = {
  ntfy_enabled: boolean;
  ntfy_server_url: string;
  ntfy_topic: string;
  ntfy_token: string;
  admin_url: string;
  reminder_hours: number;
};

function toForm(settings: NotificationSettings): FormState {
  return {
    ntfy_enabled: settings.ntfy_enabled,
    ntfy_server_url: settings.ntfy_server_url ?? "",
    ntfy_topic: settings.ntfy_topic ?? "",
    // Das gespeicherte Token kommt nie zurück - leer = unverändert lassen.
    ntfy_token: "",
    admin_url: settings.admin_url ?? "",
    reminder_hours: settings.reminder_hours,
  };
}

/** Letzter Versand fehlgeschlagen (und seither nichts erfolgreich verschickt)? */
export function ntfyFailing(settings: NotificationSettings): boolean {
  if (!settings.last_send_error || !settings.last_send_error_at) return false;
  return !settings.last_sent_at || settings.last_send_error_at > settings.last_sent_at;
}

const NTFY_FORM_ID = "admin-ntfy-form";

/** Alarme per ntfy (Einstellungen › Benachrichtigungen, Reiter «Alarme»). */
export function AdminNtfySettings({ settings, onSettingsChange }: { settings: NotificationSettings; onSettingsChange: (settings: NotificationSettings) => void }) {
  const t = useTranslations("admin.notifications");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [form, setForm] = useState<FormState>(() => toForm(settings));
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const tokenRef = useRef<HTMLInputElement>(null);

  const dirty = JSON.stringify(form) !== JSON.stringify(toForm(settings));
  const failing = ntfyFailing(settings);

  async function save(payload: NotificationSettingsWrite) {
    setSaving(true);
    try {
      const updated = await stepUpFetch<NotificationSettings>("platform-settings", "/api/admin/notifications", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      onSettingsChange(updated);
      setForm(toForm(updated));
      showToast(t("saved"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  function payloadFromForm(overrides: Partial<NotificationSettingsWrite> = {}): NotificationSettingsWrite {
    return {
      ntfy_enabled: form.ntfy_enabled,
      ntfy_server_url: form.ntfy_server_url.trim() || null,
      ntfy_topic: form.ntfy_topic.trim() || null,
      ntfy_token: form.ntfy_token.trim() ? form.ntfy_token.trim() : null,
      admin_url: form.admin_url.trim() || null,
      reminder_hours: form.reminder_hours,
      ...overrides,
    };
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await save(payloadFromForm());
  }

  async function removeToken() {
    const confirmed = await confirm({ title: t("removeTokenTitle"), message: t("removeTokenConfirm"), tone: "danger", confirmLabel: t("removeToken") });
    if (confirmed) await save(payloadFromForm({ ntfy_token: "" }));
  }

  async function sendTest() {
    setTesting(true);
    try {
      const result = await browserApiFetch<NotificationTestResult>("/api/admin/notifications/test", { method: "POST" });
      if (result.ok) showToast(t("testSent"), "success");
      else showToast(t("testFailed", { error: result.error ?? "" }), "error");
      onSettingsChange(await browserApiFetch<NotificationSettings>("/api/admin/notifications"));
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("testFailed", { error: "" }), "error");
    } finally {
      setTesting(false);
    }
  }

  const testButton = (
    <button type="button" className="button-secondary" onClick={() => void sendTest()} disabled={testing || dirty || !settings.ntfy_server_url}>
      {testing ? "…" : t("sendTest")}
    </button>
  );
  const reminder = form.reminder_hours;

  return (
    <div className="grid">
      {failing && settings.last_send_error_at ? (
        <AdminCallout
          tone="danger"
          title={t("failing.title", { time: formatDateTime(settings.last_send_error_at, locale) })}
          actions={
            <>
              <button type="button" className="button-secondary" onClick={() => tokenRef.current?.focus()}>{t("failing.replaceToken")}</button>
              {testButton}
            </>
          }
        >
          {t("failing.text", { error: settings.last_send_error ?? "" })}
        </AdminCallout>
      ) : null}

      <div className="admin-split">
        <section className="card grid">
          <DataToolbar
            title={t("ntfyTitle")}
            description={t("ntfyDescription")}
            actions={settings.ntfy_token_set ? (
              <button type="button" className="button-danger" onClick={() => void removeToken()} disabled={saving}>{t("removeToken")}</button>
            ) : undefined}
          />
          <form id={NTFY_FORM_ID} className="grid" onSubmit={submit}>
            <Switch
              checked={form.ntfy_enabled}
              onChange={(checked) => setForm((f) => ({ ...f, ntfy_enabled: checked }))}
              label={t("enabledLabel")}
              help={t("enabledHelp")}
            />
            <h4 className="admin-form-section-title">{t("sections.connection")}</h4>
            <div className="two-col">
              <label className="field-stack">
                <span className="field-label">{t("serverUrl")}</span>
                <input
                  value={form.ntfy_server_url}
                  onChange={(e) => setForm((f) => ({ ...f, ntfy_server_url: e.target.value }))}
                  placeholder="https://ntfy.example.com" // i18n-ok: Beispiel-URL, keine UI-Sprache
                  inputMode="url"
                />
              </label>
              <label className="field-stack">
                <span className="field-label">{t("topic")}</span>
                <input
                  className="admin-notify-mono-input"
                  value={form.ntfy_topic}
                  onChange={(e) => setForm((f) => ({ ...f, ntfy_topic: e.target.value }))}
                  placeholder="hocx-alerts" // i18n-ok: Beispiel-Topic, keine UI-Sprache
                />
                <span className="field-help">{t("topicHelp")}</span>
              </label>
            </div>
            <label className="field-stack">
              <span className="field-label">{t("token")}</span>
              <input
                ref={tokenRef}
                type="password"
                value={form.ntfy_token}
                onChange={(e) => setForm((f) => ({ ...f, ntfy_token: e.target.value }))}
                placeholder={settings.ntfy_token_set ? t("tokenSetPlaceholder") : t("tokenPlaceholder")}
                autoComplete="new-password"
              />
              <span className="field-help">{t("tokenHelp")}</span>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("adminUrl")}</span>
              <input
                value={form.admin_url}
                onChange={(e) => setForm((f) => ({ ...f, admin_url: e.target.value }))}
                placeholder="https://admin.example.com" // i18n-ok: Beispiel-URL, keine UI-Sprache
                inputMode="url"
              />
              <span className="field-help">{t("adminUrlHelp")}</span>
            </label>
            <h4 className="admin-form-section-title">{t("sections.reminder")}</h4>
            <label className="field-stack admin-notify-reminder">
              <span className="field-label">
                {t("reminderHours")}{" "}
                <HelpPopover topic={t("reminderHours")}>{t("reminderPopover")}</HelpPopover>
              </span>
              <input
                type="number"
                min={0}
                max={168}
                value={form.reminder_hours}
                onChange={(e) => setForm((f) => ({ ...f, reminder_hours: Math.max(0, Math.min(168, Number(e.target.value) || 0)) }))}
              />
              <span className="field-help">{t("reminderHelp")}</span>
            </label>
            {!failing && settings.last_sent_at ? (
              <StatusBanner tone="success" message={t("lastSent", { time: formatDateTime(settings.last_sent_at, locale) })} />
            ) : null}
          </form>
        </section>

        <div className="admin-split-side">
          <section className="card admin-side-card" aria-labelledby="admin-ntfy-when">
            <h3 id="admin-ntfy-when" className="admin-side-card-title">{t("when.title")}</h3>
            <ul className="admin-info-list">
              {(["opened", "escalated", "reminder", "resolved"] as const).map((key, index) => (
                <li key={key}>
                  <span className={`admin-info-list-mark admin-info-list-mark-${["warning", "danger", "info", "success"][index]}`} aria-hidden="true">{index + 1}</span>
                  <span className="admin-info-list-text">
                    <span className="admin-info-list-title">{t(`when.${key}.title`)}</span>
                    <span className="muted">
                      {key === "reminder" ? (reminder === 0 ? t("when.reminder.off") : t("when.reminder.every", { hours: reminder })) : t(`when.${key}.text`)}
                    </span>
                  </span>
                </li>
              ))}
            </ul>
          </section>
          <section className="card admin-side-card" aria-labelledby="admin-ntfy-phone">
            <h3 id="admin-ntfy-phone" className="admin-side-card-title">{t("phone.title")}</h3>
            <ul className="admin-info-list">
              {(["warning", "resolved"] as const).map((key) => (
                <li key={key}>
                  <span className={`admin-info-list-mark admin-info-list-mark-${key === "warning" ? "info" : "success"}`} aria-hidden="true">hX</span>
                  <span className="admin-info-list-text">
                    <span className="admin-info-list-title">{t(`phone.${key}.title`)}</span>
                    <span className="muted">{t(`phone.${key}.text`)}</span>
                  </span>
                </li>
              ))}
            </ul>
            <p className="admin-side-card-note">{t("phone.hint")}</p>
          </section>
        </div>
      </div>

      <AdminCallout
        actions={
          <>
            {testButton}
            <button type="submit" form={NTFY_FORM_ID} className="button-primary" disabled={saving || !dirty}>{saving ? "…" : t("save")}</button>
          </>
        }
      >
        {t("saveBeforeTest")} {t("stepUpNote")}
      </AdminCallout>
    </div>
  );
}

/** Statusendpunkt für die Überwachung von aussen (Reiter «Überwachung von aussen»). */
export function AdminStatusEndpoint({
  settings,
  onSettingsChange,
  response,
}: {
  settings: NotificationSettings;
  onSettingsChange: (settings: NotificationSettings) => void;
  /** Antwort, die der Endpunkt gerade gäbe (aus dem Systemstatus abgeleitet), null = unbekannt */
  response: { httpStatus: number; body: Record<string, unknown> } | null;
}) {
  const t = useTranslations("admin.notifications");
  const showToast = useToast();
  const confirm = useConfirm();

  async function rotateStatusToken() {
    if (settings.status_token_set) {
      const confirmed = await confirm({ title: t("rotateTitle"), message: t("rotateConfirm"), confirmLabel: t("rotate") });
      if (!confirmed) return;
    }
    try {
      const updated = await stepUpFetch<NotificationSettings>("platform-settings", "/api/admin/notifications/status-token", { method: "POST" });
      onSettingsChange(updated);
      showToast(t("rotated"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("saveFailed"), "error");
    }
  }

  return (
    <div className="grid">
      <div className="admin-split">
        <section className="card grid">
          <DataToolbar
            title={t("statusTitle")}
            description={t("statusDescription")}
            actions={
              <button type="button" className="button-secondary" onClick={() => void rotateStatusToken()}>
                {settings.status_token_set ? t("rotate") : t("createToken")}
              </button>
            }
          />
          {settings.status_url ? (
            <div className="grid">
              <StatusBanner tone="warning" message={t("statusTokenOnce")} />
              <CopyField label={t("statusUrl")} value={settings.status_url} />
            </div>
          ) : settings.status_token_set ? (
            <dl className="admin-key-value">
              <div>
                <dt>{t("statusUrl")}</dt>
                <dd><code>{t("statusUrlMasked", { hint: settings.status_token_hint ?? "" })}</code></dd>
              </div>
              <div>
                <dt>{t("statusToken")}</dt>
                <dd>{t("statusTokenMasked", { hint: settings.status_token_hint ?? "" })}</dd>
              </div>
            </dl>
          ) : (
            <p className="muted">{t("noStatusToken")}</p>
          )}
          <p className="field-help">{t("stepUpNote")}</p>
        </section>
        <section className="card admin-side-card" aria-labelledby="admin-status-kuma">
          <h3 id="admin-status-kuma" className="admin-side-card-title">{t("kuma.title")}</h3>
          <ol className="admin-info-list">
            {(["type", "url", "codes", "interval"] as const).map((key, index) => (
              <li key={key}>
                <span className="admin-info-list-mark admin-info-list-mark-info" aria-hidden="true">{index + 1}</span>
                <span className="admin-info-list-text"><span>{t(`kuma.${key}`)}</span></span>
              </li>
            ))}
          </ol>
        </section>
      </div>
      {response ? (
        <section className="card grid" aria-labelledby="admin-status-response">
          <div>
            <h3 id="admin-status-response" className="admin-side-card-title">{t("response.title")}</h3>
            <p className="muted">{t("response.description")}</p>
          </div>
          <pre className="admin-notify-code">
            {`HTTP/1.1 ${response.httpStatus} ${response.httpStatus === 200 ? "OK" : "Service Unavailable"}\ncontent-type: application/json\n\n${JSON.stringify(response.body, null, 2)}` /* i18n-ok: HTTP-Antwort im Wortlaut */}
          </pre>
        </section>
      ) : null}
    </div>
  );
}
