"use client";

// Einstellungen › Termine › «Erinnerungen an Sitzungen» (1.19 D2, Entscheide R5-R8): an/aus, bis zu
// drei Zeitpunkte in Tagen vor dem Termin (Versand ab 07:00), «An wen» (alle Eingeladenen ausser
// Abgemeldeten = Vorgabe, nur wer noch nicht geantwortet hat, nur Angemeldete; Abgemeldete nie) und eine
// Vorschau der Nachricht (derselbe Aufbau wie der echte Versand). Nach dem Update aus (R7). Die Kanäle
// (App, E-Mail) wählt jede Person in ihren Benachrichtigungen. Ändern: settings.manage
// (PUT /api/event-reminder-settings). Eigene Zeitpunkte je Sitzungsvorlage: Vorlageneinstellungen.
import { FormEvent, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import Link from "next/link";

import { ProfileSection } from "@/components/settings/profile-section";
import {
  MAX_REMINDER_TIMES,
  REMINDER_DAY_OPTIONS,
  ReminderAudienceSelect,
  ReminderTimesEditor,
  normalizeReminderDays,
  type ReminderAudience,
} from "@/components/settings/reminder-times-editor";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";

type Settings = { enabled: boolean; days: number[]; audience: ReminderAudience; email_enabled?: boolean };
type Preview = { subject: string; html: string; has_links: boolean; confidential: boolean; sample: boolean };

export { MAX_REMINDER_TIMES, REMINDER_DAY_OPTIONS, normalizeReminderDays };

function same(a: Settings, b: Settings): boolean {
  return a.enabled === b.enabled && a.audience === b.audience && a.days.join(",") === b.days.join(",");
}

/** Vorschau der Nachricht: Betreff und die echte Mail-Darstellung (ohne Skripte, ohne Zugriff auf die Seite). */
function ReminderPreview({ days }: { days: number }) {
  const t = useTranslations("eventReminders");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    browserApiFetch<Preview>(`/api/event-reminder-settings/preview?days=${days}`)
      .then((value) => {
        if (!active) return;
        setPreview(value);
        setFailed(false);
      })
      .catch(() => active && setFailed(true));
    return () => {
      active = false;
    };
  }, [days]);

  if (failed) return <StatusBanner tone="error" message={t("preview.failed")} />;
  if (!preview) return null;
  return (
    <div className="field-stack" data-testid="event-reminder-preview">
      <span className="field-label">{t("preview.title")}</span>
      <p className="field-help">{preview.sample ? t("preview.sample") : t("preview.real")}</p>
      <p className="event-reminder-preview-subject">{t("preview.subject", { subject: preview.subject })}</p>
      <iframe className="event-reminder-preview-frame" title={t("preview.frameTitle")} sandbox="" srcDoc={preview.html} />
      <span className="field-help">
        {preview.confidential ? t("preview.confidential") : preview.has_links ? t("preview.withButtons") : t("preview.noButtons")}
      </span>
    </div>
  );
}

export function EventReminderSettings() {
  const t = useTranslations("eventReminders");
  const showToast = useToast();
  const [stored, setStored] = useState<Settings | null>(null);
  const [draft, setDraft] = useState<Settings | null>(null);
  const [failed, setFailed] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    browserApiFetch<Settings>("/api/event-reminder-settings")
      .then((value) => {
        if (!active) return;
        setStored(value);
        setDraft(value);
      })
      .catch(() => active && setFailed(true));
    return () => {
      active = false;
    };
  }, []);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft || !stored || same(draft, stored)) return;
    setSaving(true);
    try {
      const saved = await browserApiFetch<Settings>("/api/event-reminder-settings", {
        method: "PUT",
        body: JSON.stringify({ enabled: draft.enabled, days: draft.days, audience: draft.audience }),
      });
      setStored(saved);
      setDraft(saved);
      showToast(t("saved"), "success");
    } catch {
      showToast(t("saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <ProfileSection id="event-reminders" title={t("title")} description={t("description")}>
      {failed ? <StatusBanner tone="error" message={t("loadFailed")} /> : null}
      {draft ? (
        <form className="grid" onSubmit={save} data-help-id="settings.event_reminders">
          {stored?.email_enabled === false ? <StatusBanner tone="warning" message={t("emailOff")} /> : null}
          <Switch checked={draft.enabled} onChange={(enabled) => setDraft({ ...draft, enabled })} label={t("enabled")} help={t(`enabledHelp.${draft.audience}`)} />
          <ReminderTimesEditor id="event-reminders" days={draft.days} onChange={(days) => setDraft({ ...draft, days })} />
          <ReminderAudienceSelect
            id="event-reminders-audience"
            value={draft.audience}
            onChange={(audience) => setDraft({ ...draft, audience: audience ?? "invited" })}
          />
          <p className="field-help event-reminder-note">{t("lateHint")}</p>
          <span className="field-help">
            {t.rich("channelHint", { link: (chunks) => <Link href="/profile/notifications">{chunks}</Link> })}
          </span>
          <div className="table-actions table-actions-start">
            <button type="submit" className="button-primary" disabled={saving || !stored || same(draft, stored)}>
              {t("save")}
            </button>
          </div>
        </form>
      ) : null}
      {draft && stored ? <ReminderPreview days={stored.days[0] ?? 2} /> : null}
    </ProfileSection>
  );
}
