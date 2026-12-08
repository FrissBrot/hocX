"use client";

import type { Route } from "next";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { RetryImage } from "@/components/ui/retry-image";
import { browserApiBaseUrl, browserApiFetch } from "@/lib/api/client";
import type { TimeMarker, TimeMarkerPage } from "@/lib/photos/time-markers";
import { formatDate, formatDateTileParts, formatInteger } from "@/lib/utils/format";

// Termin › Reiter «Aktivitäten» (Design «hocX Ablage Aktionen», Artboard 53288f050355):
// Aktivitäten, die zeitlich im Termin liegen, nach Tagen, mit Mini-Bildern und Fotozahl.
// Lesen wie Termine › Aktivitäten mit photos.read (GET /api/time-markers).

export type EventActivity = TimeMarker & { preview_thumbnail_urls?: string[] };

/** Zeiträume (Lager als Ganzes) und Tagestitel sind keine Programmpunkte. */
const HIDDEN_KINDS = new Set(["period", "day"]);

/** Aktivitäten im Zeitraum des Termins laden; ohne Recht/Termin bleibt die Liste leer (kein Reiter). */
export function useEventActivities(eventId: string | null, from: string | null, to: string | null, enabled: boolean) {
  const [items, setItems] = useState<EventActivity[] | null>(null);
  useEffect(() => {
    if (!enabled || !eventId || !from) {
      setItems(null);
      return;
    }
    let cancelled = false;
    const params = new URLSearchParams({ date_from: from, date_to: to || from, limit: "500", previews: "2" });
    browserApiFetch<TimeMarkerPage>(`/api/time-markers?${params.toString()}`)
      .then((page) => {
        if (!cancelled) setItems(((page?.items ?? []) as EventActivity[]).filter((item) => !HIDDEN_KINDS.has(item.kind)));
      })
      .catch(() => {
        if (!cancelled) setItems([]);
      });
    return () => {
      cancelled = true;
    };
  }, [enabled, eventId, from, to]);
  return items;
}

type Day = { day: string; items: EventActivity[] };

export function groupActivitiesByDay(items: EventActivity[]): Day[] {
  const days = new Map<string, EventActivity[]>();
  for (const item of [...items].sort((a, b) => (a.starts_at < b.starts_at ? -1 : a.starts_at > b.starts_at ? 1 : 0))) {
    const day = item.starts_at.slice(0, 10);
    days.set(day, [...(days.get(day) ?? []), item]);
  }
  return [...days.entries()].map(([day, list]) => ({ day, items: list }));
}

export function EventActivitiesTab({ items, canManage }: { items: EventActivity[]; canManage: boolean }) {
  const t = useTranslations("events.activities");
  const locale = useLocale();
  const days = useMemo(() => groupActivitiesByDay(items), [items]);
  const photos = items.reduce((sum, item) => sum + item.photo_count, 0);
  const source = items.find((item) => item.source_title)?.source_title ?? null;

  return (
    <section className="event-activities" aria-labelledby="event-activities-lead">
      <div className="event-activities-head">
        <span className="event-activities-lead">
          <span id="event-activities-lead" className="muted">{t("lead")}</span>
          <span className="event-activities-source">
            {source ? t("sourceCount", { source, count: items.length }) : t("count", { count: items.length })}
          </span>
        </span>
        {canManage ? (
          <Link className="event-activities-manage" href={"/events/activities" as Route}>{t("manage")}</Link>
        ) : null}
      </div>
      {/* Eigene Scroll-Fläche: per Tab erreichbar, damit sie auch mit Pfeiltasten scrollt */}
      <div className="event-activities-scroll" tabIndex={0} aria-label={t("listLabel")}>
        {days.map(({ day, items: list }) => {
          const parts = formatDateTileParts(day, locale);
          return (
            <div key={day} className="event-activities-day">
              <span className="event-activities-day-label">
                {parts.weekday}
                <small>{formatDate(day).slice(0, 6)}</small>
              </span>
              <div className="event-activities-list">
                {list.map((item) => (
                  <div key={item.id} className="event-activity">
                    <span className="event-activity-time num">
                      {item.all_day ? t("allDay") : `${item.starts_at.slice(11, 16)}–${item.ends_at.slice(11, 16)}`}
                    </span>
                    <span className="event-activity-title">
                      {item.title}
                      {item.location ? <small> · {item.location}</small> : null}
                    </span>
                    {item.photo_count > 0 ? (
                      <Link
                        className="event-activity-photos"
                        href={`/photos/activities/${item.id}` as Route}
                        aria-label={t("photosLabel", { count: item.photo_count, title: item.title })}
                      >
                        <span className="event-activity-thumbs" aria-hidden="true">
                          {(item.preview_thumbnail_urls ?? []).map((url) => (
                            <RetryImage key={url} src={`${browserApiBaseUrl}${url}`} alt="" loading="lazy" />
                          ))}
                        </span>
                        {t("photos", { count: item.photo_count })}
                      </Link>
                    ) : null}
                  </div>
                ))}
              </div>
            </div>
          );
        })}
      </div>
      <div className="event-activities-foot">
        <span className="muted">{t("summary", { days: days.length, count: items.length })}</span>
        <span className="muted">{t("photosTotal", { count: photos, formatted: formatInteger(photos, locale) })}</span>
      </div>
    </section>
  );
}
