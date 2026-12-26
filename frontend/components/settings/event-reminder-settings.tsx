"use client";

// Einstellungen › Termine › «Erinnerungen an Sitzungen» (1.19 D2, Entscheide R5-R8): an/aus und bis zu
// drei Zeitpunkte in Tagen vor dem Termin (Versand ab 07:00). Nach dem Update aus (R7). Wer erinnert
// wird, ist fest (alle Eingeladenen ausser Abgemeldeten, R6); Kanäle wählt jede Person selbst.
// Ändern: settings.manage (PUT /api/event-reminder-settings).
import { FormEvent, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ProfileSection } from "@/components/settings/profile-section";
import { ActionIcon } from "@/components/ui/action-icons";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";

type Settings = { enabled: boolean; days: number[]; email_enabled?: boolean };

export const REMINDER_DAY_OPTIONS = [1, 2, 3, 4, 5, 6, 7, 10, 14, 21, 30] as const;
export const MAX_REMINDER_TIMES = 3;

/** Zeitpunkte absteigend und ohne Doppel (wie das Backend). */
export function normalizeReminderDays(days: number[]): number[] {
  return [...new Set(days)].sort((a, b) => b - a).slice(0, MAX_REMINDER_TIMES);
}

function same(a: Settings, b: Settings): boolean {
  return a.enabled === b.enabled && a.days.join(",") === b.days.join(",");
}

export function EventReminderSettings() {
  const t = useTranslations("tenantSettings.eventReminders");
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
        body: JSON.stringify({ enabled: draft.enabled, days: draft.days }),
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

  const available = draft ? REMINDER_DAY_OPTIONS.filter((day) => !draft.days.includes(day)) : [];

  return (
    <ProfileSection id="event-reminders" title={t("title")} description={t("description")}>
      {failed ? <StatusBanner tone="error" message={t("loadFailed")} /> : null}
      {draft ? (
        <form className="grid" onSubmit={save} data-help-id="settings.event_reminders">
          {stored?.email_enabled === false ? <StatusBanner tone="info" message={t("emailOff")} /> : null}
          <Switch checked={draft.enabled} onChange={(enabled) => setDraft({ ...draft, enabled })} label={t("enabled")} />
          <div className="field-stack">
            <span className="field-label" id="event-reminders-times">{t("timesLabel")}</span>
            <ul className="event-reminder-times" aria-labelledby="event-reminders-times">
              {draft.days.map((day) => {
                const label = t("dayOption", { count: day });
                return (
                  <li key={day} className="event-reminder-time">
                    <span>{label}</span>
                    <button
                      type="button"
                      className="button-ghost"
                      disabled={draft.days.length <= 1}
                      aria-label={t("remove", { label })}
                      onClick={() => setDraft({ ...draft, days: draft.days.filter((value) => value !== day) })}
                    >
                      <ActionIcon name="close" />
                    </button>
                  </li>
                );
              })}
            </ul>
            {draft.days.length < MAX_REMINDER_TIMES ? (
              <Select
                aria-label={t("add")}
                value=""
                onChange={(event) => {
                  const day = Number(event.target.value);
                  if (day) setDraft({ ...draft, days: normalizeReminderDays([...draft.days, day]) });
                }}
              >
                <option value="">{t("add")}</option>
                {available.map((day) => (
                  <option key={day} value={day}>{t("dayOption", { count: day })}</option>
                ))}
              </Select>
            ) : (
              <span className="field-help">{t("max")}</span>
            )}
          </div>
          <span className="field-help">{t("lateHint")}</span>
          <div className="table-actions table-actions-start">
            <button type="submit" className="button-primary" disabled={saving || !stored || same(draft, stored)}>
              {t("save")}
            </button>
          </div>
        </form>
      ) : null}
    </ProfileSection>
  );
}
