"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { dateParts, daysBetween, todayIso } from "@/components/mobile/mobile-utils";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import type { AttendanceTaskStatus, MyEventItem, RsvpPayload } from "@/lib/attendance/api";
import { toIntlLocale } from "@/lib/utils/format";

import { shortDayMonth } from "./widget-timeline";

type Answered = { rsvp: "accepted" | "declined"; title: string; date: string; note: string | null };

/** Zustand der Anmelde-Aufgaben im Widget: welche gerade beantwortet wurden (verschwinden aus der
 * Gruppe) und die zuletzt beantwortete für die «Rückgängig»-Zeile (wie beim Abhaken einer Pendenz). */
export function useAttendanceTasks(items: MyEventItem[]) {
  const t = useTranslations("events.attendance");
  const tReg = useTranslations("dashboard.timeline.registration");
  const showToast = useToast();
  const [answered, setAnswered] = useState<Record<string, Answered>>({});
  const [last, setLast] = useState<{ id: string } & Answered | null>(null);
  const [busy, setBusy] = useState<Record<string, boolean>>({});

  async function submit(item: MyEventItem, payload: RsvpPayload) {
    setBusy((current) => ({ ...current, [item.event_id]: true }));
    try {
      await browserApiFetch<MyEventItem>(`/api/my/events/${item.event_id}/rsvp`, { method: "POST", body: JSON.stringify(payload) });
      if (payload.rsvp === null) {
        setAnswered((current) => {
          const next = { ...current };
          delete next[item.event_id];
          return next;
        });
        setLast((current) => (current?.id === item.event_id ? null : current));
      } else {
        const record: Answered = { rsvp: payload.rsvp, title: item.title, date: item.event_date, note: payload.reason_note ?? null };
        setAnswered((current) => ({ ...current, [item.event_id]: record }));
        setLast({ id: item.event_id, ...record });
      }
    } catch (error) {
      // Anmelde-spezifische Rückfallmeldung (Design-Schliff 1.18, Zustand «Speichern fehlgeschlagen»)
      showToast(apiErrorMessage(error, t, "apiErrors", tReg("saveFailed")), "error");
      throw error;
    } finally {
      setBusy((current) => ({ ...current, [item.event_id]: false }));
    }
  }

  const visible = items.filter((item) => !answered[item.event_id]);
  return { visible, last, busy, submit };
}

/** Eine Anmelde-Aufgabe (Design 1.18): Datum, Titel, Anmeldeschluss bzw. «geschlossen», und die
 * Knöpfe «Ich komme» / «Ich komme nicht». Beim Abmelden klappt ein freiwilliges Grundfeld auf. */
export function AttendanceTaskRow({
  item,
  busy,
  onSubmit,
}: {
  item: MyEventItem;
  busy: boolean;
  onSubmit: (payload: RsvpPayload) => Promise<void>;
}) {
  const t = useTranslations("dashboard.timeline.registration");
  const tRsvp = useTranslations("events.attendance.rsvp");
  const locale = useLocale();
  const intlLocale = toIntlLocale(locale);
  const [declining, setDeclining] = useState(false);
  const [note, setNote] = useState("");

  const deadlineSoon = item.deadline_at ? daysBetween(todayIso(), item.deadline_at.slice(0, 10)) <= 3 : false;
  const deadlineLabel = item.deadline_at
    ? t("registerBy", { date: `${dateParts.weekdayShort(item.deadline_at, locale)} ${shortDayMonth(item.deadline_at, intlLocale)}` })
    : null;
  const meta = [item.start_time ? item.start_time.slice(0, 5) : "", item.location ?? ""].filter(Boolean).join(" · ");

  return (
    <li className="dash-rsvp">
      <span className="dash-date-tile" aria-hidden="true">
        <span className="dash-date-tile-month">{dateParts.monthShort(item.event_date, locale)}</span>
        <span className="dash-date-tile-day num">{dateParts.day(item.event_date)}</span>
        <span className="dash-date-tile-weekday">{dateParts.weekdayShort(item.event_date, locale)}</span>
      </span>
      <div className="dash-rsvp-main">
        <span className="dash-rsvp-title">{item.title}</span>
        <span className="dash-rsvp-sub">
          {item.can_respond ? (
            <>
              {deadlineLabel ? <span className={`dash-rsvp-deadline${deadlineSoon ? " dash-rsvp-deadline-soon" : ""}`}>{deadlineLabel}</span> : null}
              {meta ? <span>{meta}</span> : null}
            </>
          ) : (
            <span>{item.contact ? t("closedContact", { name: item.contact }) : t("closed")}</span>
          )}
        </span>
      </div>
      {item.can_respond ? (
        <div className="dash-rsvp-actions">
          <div className="dash-rsvp-buttons">
            <button
              type="button"
              className="button-secondary"
              disabled={busy}
              onClick={() => {
                setDeclining(false);
                void onSubmit({ rsvp: "accepted" });
              }}
            >
              {tRsvp("accept")}
            </button>
            <button
              type="button"
              className="button-secondary"
              aria-pressed={declining}
              aria-expanded={declining}
              disabled={busy}
              onClick={() => setDeclining((value) => !value)}
            >
              {tRsvp("decline")}
            </button>
          </div>
          {declining ? (
            <div className="dash-rsvp-why">
              <input
                type="text"
                className="dash-rsvp-reason"
                maxLength={500}
                placeholder={t("reasonPlaceholder")}
                aria-label={tRsvp("noteLabel")}
                value={note}
                onChange={(event) => setNote(event.target.value)}
              />
              <button
                type="button"
                className="button-primary"
                disabled={busy}
                onClick={() => void onSubmit({ rsvp: "declined", reason_category: "none", reason_note: note.trim() || null })}
              >
                {tRsvp("confirmDecline")}
              </button>
            </div>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

/** «Rückgängig»-Zeile nach dem Beantworten (wie beim Abhaken einer Pendenz). */
export function AttendanceUndo({
  last,
  busy,
  onUndo,
}: {
  last: { id: string; rsvp: "accepted" | "declined"; title: string; date: string; note: string | null };
  busy: boolean;
  onUndo: () => void;
}) {
  const t = useTranslations("dashboard.timeline.registration");
  const locale = useLocale();
  const intlLocale = toIntlLocale(locale);
  const dateLabel = `${dateParts.weekdayShort(last.date, locale)} ${shortDayMonth(last.date, intlLocale)}`;
  const label =
    last.rsvp === "accepted"
      ? t("acceptedUndo", { title: last.title, date: dateLabel })
      : last.note
        ? t("declinedUndoReason", { title: last.title, reason: last.note })
        : t("declinedUndo", { title: last.title });
  return (
    <div className="dash-undo" role="status">
      <span>{label}</span>
      <button type="button" className="dash-undo-button" aria-label={t("undoAria", { title: last.title })} disabled={busy} onClick={onUndo}>
        {t("undo")}
      </button>
    </div>
  );
}

/** Statuszeichen je Termin in «Termine & Fristen» (Design 1.18). */
export function AttendanceChip({ status }: { status: AttendanceTaskStatus }) {
  const t = useTranslations("dashboard.timeline.registration.status");
  return <span className={`dash-event-chip dash-event-chip-${status}`}>{t(status)}</span>;
}
