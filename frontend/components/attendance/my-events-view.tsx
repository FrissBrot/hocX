"use client";

import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { RsvpControls } from "@/components/attendance/rsvp-controls";
import { LoadState } from "@/components/ui/load-state";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import type { MyEventItem, RsvpPayload } from "@/lib/attendance/api";
import { formatDateRange, formatWeekdayDate } from "@/lib/utils/format";
import { formatTimeValue } from "@/lib/utils/time";

/** «Meine Termine» (1.16, Konzept 6.5): Termine, zu denen ich eingeladen bin, mit «Ich komme» /
 * «Ich komme nicht». Nur Eckdaten (Datum, Zeit, Ort, Titel), keine Namen anderer. */
export function MyEventsView() {
  const t = useTranslations("events.attendance.my");
  const tAttendance = useTranslations("events.attendance");
  const locale = useLocale();
  const showToast = useToast();
  const [items, setItems] = useState<MyEventItem[] | null | false>(null);

  const load = useCallback(() => {
    browserApiFetch<MyEventItem[]>("/api/my/events").then(setItems).catch(() => setItems(false));
  }, []);
  useEffect(load, [load]);

  async function respond(item: MyEventItem, payload: RsvpPayload) {
    try {
      const updated = await browserApiFetch<MyEventItem>(`/api/my/events/${item.event_id}/rsvp`, { method: "POST", body: JSON.stringify(payload) });
      setItems((current) => (current ? current.map((entry) => (entry.event_id === updated.event_id ? updated : entry)) : current));
      showToast(payload.rsvp === "declined" ? t("declinedToast") : t("savedToast"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tAttendance, "apiErrors", tAttendance("saveFailed")), "error");
      throw error;
    }
  }

  return (
    <section className="panel grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">{t("description")}</p>
        </div>
      </div>
      {items === null || items === false ? (
        <LoadState failed={items === false} onRetry={load} />
      ) : items.length === 0 ? (
        <p className="muted">{t("empty")}</p>
      ) : (
        <ul className="my-events-list">
          {items.map((item) => {
            const time = [formatTimeValue(item.start_time), formatTimeValue(item.end_time)].filter(Boolean).join(" – ");
            return (
              <li key={item.event_id} className="card my-events-card">
                <div className="my-events-head">
                  <strong>{item.title}</strong>
                  <span className="muted num">
                    {item.event_end_date && item.event_end_date !== item.event_date
                      ? formatDateRange(item.event_date, item.event_end_date)
                      : formatWeekdayDate(item.event_date, locale)}
                    {time ? ` · ${time}` : ""}
                    {item.location ? ` · ${item.location}` : ""}
                  </span>
                </div>
                <RsvpControls
                  rsvp={item.rsvp}
                  rsvpLate={item.rsvp_late}
                  canRespond={item.can_respond}
                  deadlineAt={item.deadline_at}
                  onSubmit={(payload) => respond(item, payload)}
                />
                {item.reason ? (
                  <span className="field-help">
                    {t("ownReason", { reason: tAttendance(`reasons.${item.reason.category}`) })}
                  </span>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
