"use client";

import Link from "next/link";
import { FormEvent, useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DataToolbar } from "@/components/ui/data-table";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";
import type { EmailSettings, EmailSettingsWrite, NotificationTestResult, SmtpSecurity } from "@/types/api";

type FormState = {
  email_enabled: boolean;
  smtp_host: string;
  smtp_port: string;
  smtp_security: SmtpSecurity;
  smtp_username: string;
  smtp_password: string;
  email_from_address: string;
  email_from_name: string;
  email_link_base_url: string;
};

function toForm(settings: EmailSettings): FormState {
  return {
    email_enabled: settings.email_enabled,
    smtp_host: settings.smtp_host ?? "",
    smtp_port: String(settings.smtp_port),
    smtp_security: settings.smtp_security,
    smtp_username: settings.smtp_username ?? "",
    // Das gespeicherte Passwort kommt nie zurück - leer = unverändert lassen.
    smtp_password: "",
    email_from_address: settings.email_from_address ?? "",
    email_from_name: settings.email_from_name,
    email_link_base_url: settings.email_link_base_url ?? "",
  };
}

/** SMTP-Versand der Benachrichtigungen (Einstellungen › Benachrichtigungen, Reiter «E-Mail»). */
export function AdminEmailSettings({ initialSettings, onChange }: { initialSettings: EmailSettings; onChange?: (settings: EmailSettings) => void }) {
  const t = useTranslations("admin.notifications.email");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [settings, setSettings] = useState(initialSettings);
  const [form, setForm] = useState<FormState>(() => toForm(initialSettings));
  const [saving, setSaving] = useState(false);
  const [testTo, setTestTo] = useState("");
  const [testing, setTesting] = useState(false);
  const dirty = JSON.stringify(form) !== JSON.stringify(toForm(settings));
  const set = (patch: Partial<FormState>) => setForm((current) => ({ ...current, ...patch }));
  const securityLabelId = useId();

  function payload(overrides: Partial<EmailSettingsWrite> = {}): EmailSettingsWrite {
    return {
      email_enabled: form.email_enabled,
      smtp_host: form.smtp_host.trim() || null,
      smtp_port: Number(form.smtp_port) || 587,
      smtp_security: form.smtp_security,
      smtp_username: form.smtp_username.trim() || null,
      smtp_password: form.smtp_password ? form.smtp_password : null,
      email_from_address: form.email_from_address.trim() || null,
      email_from_name: form.email_from_name.trim() || "hocX",
      email_link_base_url: form.email_link_base_url.trim() || null,
      ...overrides,
    };
  }

  async function save(body: EmailSettingsWrite) {
    setSaving(true);
    try {
      const updated = await stepUpFetch<EmailSettings>("platform-settings", "/api/admin/notifications/email", { method: "PUT", body: JSON.stringify(body) });
      setSettings(updated);
      onChange?.(updated);
      setForm(toForm(updated));
      showToast(t("saved"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await save(payload());
  }

  async function removePassword() {
    if (await confirm({ title: t("removePasswordTitle"), message: t("removePasswordConfirm"), tone: "danger", confirmLabel: t("removePassword") })) {
      await save(payload({ smtp_password: "" }));
    }
  }

  async function sendTest() {
    setTesting(true);
    try {
      const result = await browserApiFetch<NotificationTestResult>("/api/admin/notifications/email/test", {
        method: "POST",
        body: JSON.stringify({ to: testTo.trim() }),
      });
      if (result.ok) showToast(t("testSent"), "success");
      else showToast(t("testFailed", { error: result.error ?? "" }), "error");
      const refreshed = await browserApiFetch<EmailSettings>("/api/admin/notifications/email");
      setSettings(refreshed);
      onChange?.(refreshed);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("testFailed", { error: "" }), "error");
    } finally {
      setTesting(false);
    }
  }

  const fromLine = t("preview.from", { name: form.email_from_name.trim() || "hocX", address: form.email_from_address.trim() || "–" });

  return (
    <div className="admin-split">
      <section className="card grid">
        <DataToolbar
          title={t("title")}
          description={t("description")}
          actions={settings.smtp_password_set ? (
            <button type="button" className="button-danger" disabled={saving} onClick={() => void removePassword()}>{t("removePassword")}</button>
          ) : undefined}
        />
        <form className="grid" onSubmit={submit}>
          <Switch checked={form.email_enabled} onChange={(checked) => set({ email_enabled: checked })} label={t("enabledLabel")} help={t("enabledHelp")} />
          <h4 className="admin-form-section-title">{t("sections.server")}</h4>
          <div className="two-col">
            <label className="field-stack">
              <span className="field-label">{t("host")}</span>
              <input value={form.smtp_host} onChange={(event) => set({ smtp_host: event.target.value })} placeholder="smtp.example.com" /> {/* i18n-ok: Beispiel-Hostname */}
            </label>
            <label className="field-stack">
              <span className="field-label">{t("port")}</span>
              <input type="number" min={1} max={65535} value={form.smtp_port} onChange={(event) => set({ smtp_port: event.target.value })} />
            </label>
          </div>
          <div className="field-stack">
            <span className="field-label" id={securityLabelId}>{t("security")}</span>
            <SegmentedControl<SmtpSecurity>
              aria-labelledby={securityLabelId}
              value={form.smtp_security}
              onChange={(value) => set({ smtp_security: value })}
              options={[
                { value: "starttls", label: t("securityStarttls") },
                { value: "ssl", label: t("securitySsl") },
                { value: "none", label: t("securityNone") },
              ]}
            />
            {form.smtp_security === "none" ? <span className="field-help admin-notify-help-danger">{t("securityNoneHelp")}</span> : null}
          </div>
          <div className="two-col">
            <label className="field-stack">
              <span className="field-label">{t("username")}</span>
              <input value={form.smtp_username} autoComplete="off" onChange={(event) => set({ smtp_username: event.target.value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("password")}</span>
              <input type="password" autoComplete="new-password" value={form.smtp_password} onChange={(event) => set({ smtp_password: event.target.value })}
                placeholder={settings.smtp_password_set ? t("passwordKeep") : ""} />
            </label>
          </div>
          <h4 className="admin-form-section-title">{t("sections.sender")}</h4>
          <div className="two-col">
            <label className="field-stack">
              <span className="field-label">{t("fromAddress")}</span>
              <input type="email" value={form.email_from_address} onChange={(event) => set({ email_from_address: event.target.value })} placeholder="noreply@example.com" /> {/* i18n-ok: Beispieladresse */}
            </label>
            <label className="field-stack">
              <span className="field-label">{t("fromName")}</span>
              <input value={form.email_from_name} maxLength={100} onChange={(event) => set({ email_from_name: event.target.value })} />
            </label>
          </div>
          <label className="field-stack">
            <span className="field-label">{t("linkBase")}</span>
            <input value={form.email_link_base_url} inputMode="url" onChange={(event) => set({ email_link_base_url: event.target.value })}
              placeholder={settings.effective_link_base_url ?? "https://app.example.com"} /> {/* i18n-ok: Beispiel-URL */}
            <span className="field-help">{t("linkBaseHelp")}</span>
          </label>
          <p className="field-help">{t("stepUpNote")}</p>
          <div className="modal-actions">
            <button type="submit" className="button-primary" disabled={!dirty || saving}>{t("save")}</button>
          </div>
        </form>
      </section>

      <div className="admin-split-side">
        <section className="card admin-side-card" aria-labelledby="admin-email-state">
          <h3 id="admin-email-state" className="admin-side-card-title">{t("state.title")}</h3>
          <dl className="admin-key-value admin-notify-facts">
            <div><dt>{t("state.lastSent")}</dt><dd>{settings.email_last_sent_at ? formatDateTime(settings.email_last_sent_at, locale) : t("neverSent")}</dd></div>
            <div><dt>{t("state.queue")}</dt><dd>{t("queue", { pending: settings.pending_count, failed: settings.failed_count })}</dd></div>
            <div><dt>{t("state.lastError")}</dt><dd>{settings.email_last_error
              ? t("state.lastErrorValue", { date: settings.email_last_error_at ? formatDateTime(settings.email_last_error_at, locale) : "–", error: settings.email_last_error })
              : t("state.noError")}</dd></div>
          </dl>
          <Link className="button-ghost admin-notify-side-link" href="/admin/operations/delivery">{t("state.delivery")}</Link>
        </section>
        <section className="card admin-side-card" aria-labelledby="admin-email-test">
          <h3 id="admin-email-test" className="admin-side-card-title">{t("testTitle")}</h3>
          <label className="field-stack">
            <span className="field-label">{t("testTo")}</span>
            <input type="email" value={testTo} onChange={(event) => setTestTo(event.target.value)} />
          </label>
          <div>
            <button type="button" className="button-secondary" disabled={testing || dirty || !testTo.trim() || !settings.smtp_host} onClick={() => void sendTest()}>
              {t("sendTest")}
            </button>
          </div>
          {dirty ? <span className="field-help">{t("saveBeforeTest")}</span> : null}
        </section>
        <section className="card admin-side-card" aria-labelledby="admin-email-preview">
          <h3 id="admin-email-preview" className="admin-side-card-title">{t("preview.title")}</h3>
          <ul className="admin-info-list">
            <li>
              <span className="admin-info-list-mark admin-info-list-mark-info" aria-hidden="true">hX</span>
              <span className="admin-info-list-text"><span className="muted">{t("preview.fromLabel")}</span><span className="admin-info-list-title">{fromLine}</span></span>
            </li>
            <li>
              <span className="admin-info-list-mark" aria-hidden="true">@</span>
              <span className="admin-info-list-text"><span className="muted">{t("preview.subjectLabel")}</span><span className="admin-info-list-title">{t("preview.subject")}</span></span>
            </li>
          </ul>
        </section>
      </div>
    </div>
  );
}
