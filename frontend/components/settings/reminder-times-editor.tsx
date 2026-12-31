"use client";

// Zeitpunkte einer Erinnerung (1.19 D2): Liste in Tagen vor dem Termin, hinzufügen/entfernen, höchstens
// drei. Gemeinsam für die Organisations-Karte und die Übersteuerung je Sitzungsvorlage.
import { useState } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { Select } from "@/components/ui/select";

export const REMINDER_DAY_OPTIONS = [1, 2, 3, 4, 5, 6, 7, 10, 14, 21, 30] as const;
export const MAX_REMINDER_TIMES = 3;
export const REMINDER_AUDIENCES = ["invited", "unanswered", "accepted"] as const;
export type ReminderAudience = (typeof REMINDER_AUDIENCES)[number];

/** Zeitpunkte absteigend und ohne Doppel (wie das Backend). */
export function normalizeReminderDays(days: number[]): number[] {
  return [...new Set(days)].sort((a, b) => b - a).slice(0, MAX_REMINDER_TIMES);
}

export function ReminderTimesEditor({ id, days, onChange }: { id: string; days: number[]; onChange: (days: number[]) => void }) {
  const t = useTranslations("eventReminders");
  const [adding, setAdding] = useState(false);
  const available = REMINDER_DAY_OPTIONS.filter((day) => !days.includes(day));
  const [pick, setPick] = useState<number | null>(null);
  const chosen = pick !== null && available.includes(pick as (typeof REMINDER_DAY_OPTIONS)[number]) ? pick : available[0] ?? null;
  const full = days.length >= MAX_REMINDER_TIMES;
  return (
    <div className="field-stack">
      <span className="field-label" id={`${id}-times`}>{t("timesLabel")}</span>
      <ul className="event-reminder-times" aria-labelledby={`${id}-times`}>
        {days.map((day) => {
          const label = t("dayOption", { count: day });
          return (
            <li key={day} className="event-reminder-time">
              <span className="event-reminder-time-icon" aria-hidden="true"><ActionIcon name="postpone" /></span>
              <span className="event-reminder-time-text">
                <strong>{label}</strong>
                <small className="muted">{t("sendFrom")}</small>
              </span>
              <button
                type="button"
                className="button-icon-soft"
                disabled={days.length <= 1}
                aria-label={t("remove", { label })}
                onClick={() => onChange(days.filter((value) => value !== day))}
              >
                <ActionIcon name="close" />
              </button>
            </li>
          );
        })}
      </ul>
      {adding && !full && chosen !== null ? (
        <div className="event-reminder-add">
          <label className="field-stack">
            <span className="field-label">{t("daysBefore")}</span>
            <Select value={String(chosen)} onChange={(event) => setPick(Number(event.target.value))}>
              {available.map((day) => (
                <option key={day} value={day}>{t("dayOption", { count: day })}</option>
              ))}
            </Select>
          </label>
          <button
            type="button"
            className="button-secondary"
            onClick={() => {
              onChange(normalizeReminderDays([...days, chosen]));
              setAdding(false);
              setPick(null);
            }}
          >
            {t("addConfirm")}
          </button>
        </div>
      ) : null}
      <div className="event-reminder-add-row">
        {!full && !adding ? (
          <button type="button" className="button-secondary" onClick={() => setAdding(true)}>
            <ActionIcon name="add" />
            {t("add")}
          </button>
        ) : null}
        <span className="field-help">{t("max")}</span>
      </div>
    </div>
  );
}

/** «An wen» (Organisation: drei Werte; Vorlage: zusätzlich «wie die Organisation» = leer). */
export function ReminderAudienceSelect({ id, value, onChange, inherit }: {
  id: string;
  value: ReminderAudience | null;
  onChange: (value: ReminderAudience | null) => void;
  inherit?: boolean;
}) {
  const t = useTranslations("eventReminders");
  return (
    <div className="field-stack">
      <label className="field-label" htmlFor={id}>{t("audienceLabel")}</label>
      <Select
        id={id}
        value={value ?? ""}
        onChange={(event) => onChange(event.target.value ? (event.target.value as ReminderAudience) : null)}
      >
        {inherit ? <option value="">{t("audience.inherit")}</option> : null}
        {REMINDER_AUDIENCES.map((audience) => (
          <option key={audience} value={audience}>{t(`audience.${audience}`)}</option>
        ))}
      </Select>
      <span className="field-help">{value ? t(`audienceHelp.${value}`) : t("audienceHelp.inherit")}</span>
    </div>
  );
}
