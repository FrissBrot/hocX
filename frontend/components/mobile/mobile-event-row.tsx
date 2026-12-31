"use client";

// Terminzeile und Autosave der mobilen Terminlisten (Termine, Übersicht). Eigenes Modul, damit die
// Übersicht nicht den Export-Dialog der Terminseite (Namespace documentStudio) mitlädt.
import { useCallback } from "react";
import { useLocale, useTranslations } from "next-intl";

import { effectiveEndDate } from "@/components/events/event-utils";
import { MobileIcon } from "@/components/mobile/mobile-icons";
import { MobileDateTile, MobileTagPill } from "@/components/mobile/mobile-ui";
import { dateParts, tagColor, todayIso } from "@/components/mobile/mobile-utils";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import type { TagConfig } from "@/lib/hooks/use-tag-config";
import type { EventPatch, EventSummary } from "@/types/api";

/**
 * Autosave des Termin-Dialogs in den mobilen Listen: lokal sofort übernehmen, Zyklen aus der
 * Antwort (sie wandern serverseitig mit dem Datum). Fehler: Toast, Dialog meldet «Nicht gespeichert».
 */
export function useMobileEventUpdate(setEvents: (update: (list: EventSummary[]) => EventSummary[]) => void) {
  const tEvents = useTranslations("events");
  const showToast = useToast();
  return useCallback(
    async (eventId: string, patch: EventPatch): Promise<boolean> => {
      // eslint-disable-next-line @typescript-eslint/no-unused-vars
      const { role_ids_base, ...fields } = patch;
      // Alte Werte der geänderten Felder merken, um sie bei einem Fehler zurückzunehmen (wie die Desktop-Liste).
      const previous: Record<string, unknown> = {};
      setEvents((list) =>
        list.map((item) => {
          if (item.id !== eventId) return item;
          for (const key of Object.keys(fields)) previous[key] = (item as Record<string, unknown>)[key];
          return { ...item, ...fields };
        })
      );
      try {
        const updated = await browserApiFetch<EventSummary>(`/api/events/${eventId}`, { method: "PATCH", body: JSON.stringify(patch) });
        setEvents((list) => list.map((item) => (item.id === eventId ? { ...item, cycle_assignments: updated.cycle_assignments } : item)));
        return true;
      } catch (error) {
        // Nur Felder zurücksetzen, die noch den fehlgeschlagenen Wert tragen (eine neuere Änderung bleibt).
        setEvents((list) =>
          list.map((item) => {
            if (item.id !== eventId) return item;
            const restored: Record<string, unknown> = { ...item };
            for (const key of Object.keys(previous)) {
              if (restored[key] === (fields as Record<string, unknown>)[key]) restored[key] = previous[key];
            }
            return restored as unknown as EventSummary;
          })
        );
        showToast(error instanceof Error ? error.message : tEvents("toasts.eventUpdateFailed"), "error");
        return false;
      }
    },
    [setEvents, showToast, tEvents]
  );
}

export function MobileEventRow({
  event,
  tagConfig,
  tile,
  showTodayLine = false,
  onOpen,
}: {
  event: EventSummary;
  tagConfig: TagConfig;
  tile: "month" | "weekday";
  showTodayLine?: boolean;
  onOpen: () => void;
}) {
  const t = useTranslations("mobile");
  const locale = useLocale();
  const past = effectiveEndDate(event).slice(0, 10) < todayIso();
  const color = event.tag ? tagColor(event.tag, tagConfig) : "";
  const range =
    event.event_end_date && event.event_end_date > event.event_date
      ? `${dateParts.dayMonth(event.event_date, locale)} – ${dateParts.dayMonth(event.event_end_date, locale)}`
      : null;
  const meta = [range, event.location].filter(Boolean).join(" · ");

  return (
    <>
      {showTodayLine ? (
        <div className="mobile-today-line">
          <span className="mobile-today-line-dot" />
          <span className="mobile-today-line-label">{t("events.todayLine", { date: dateParts.dayMonth(todayIso(), locale) })}</span>
          <span className="mobile-today-line-rule" />
        </div>
      ) : null}
      <button type="button" className="mobile-event-row" onClick={onOpen}>
        <MobileDateTile iso={event.event_date} color={color} muted={past || event.is_cancelled || !event.tag} top={tile} />
        <span className="mobile-event-row-text">
          <span className={`mobile-event-row-title${event.is_cancelled ? " mobile-text-struck mobile-muted" : ""}`}>{event.title}</span>
          <span className="mobile-event-row-meta">
            {event.is_cancelled ? (
              <MobileTagPill label={t("events.cancelled")} color="" cancelled />
            ) : event.tag ? (
              <MobileTagPill label={event.tag} color={color} />
            ) : null}
            {meta ? <span className="mobile-ellipsis">{meta}</span> : null}
          </span>
        </span>
        <span className="mobile-event-row-count" aria-label={t("events.participantCount")}>
          <MobileIcon name="people" size={14} />
          {event.participant_count || "—"}
        </span>
      </button>
    </>
  );
}
