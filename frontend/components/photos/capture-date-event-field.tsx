"use client";

import { KeyboardEvent, useId, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DatePicker } from "@/components/ui/date-picker";
import { usePopupEscape } from "@/lib/hooks/use-popup-escape";
import { formatDate, parseDateInputValue, toIntlLocale } from "@/lib/utils/format";
import { formatTimeValue } from "@/lib/utils/time";
import type { EventSummary } from "@/types/api";

// «Datum oder Termin» im Dialog «Aufnahmedatum ändern» (Design 2bcd3836c55a, 1.12): ein Feld für
// beides. Ein getipptes Datum (TT.MM.JJJJ, geparst wie DateInput über parseDateInputValue) setzt
// nur den Tag, ein Name sucht in allen Terminen der Organisation. Der Kalender-Button öffnet den
// Standard-Kalender (DatePicker) mit markierten Termin-Tagen. Tastatur wie SearchableSelect:
// Pfeile bewegen die Markierung (aria-activedescendant), Enter übernimmt, Escape schliesst die Liste.

const RECENT_LIMIT = 4;
const SEARCH_LIMIT = 20;

export type CaptureDatePick = { eventId: string | null; date: string; time: string | null };

type Option = {
  key: string;
  kind: "date" | "event";
  title: string;
  hit?: { pre: string; match: string; post: string };
  sub: string;
  side: string;
  disabled: boolean;
  pick: () => void;
};

/** Kurzer Wochentag in der UI-Sprache («Sa», «Sat», «sam.»). */
export function shortWeekday(iso: string, locale: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return new Intl.DateTimeFormat(toIntlLocale(locale), { weekday: "short", timeZone: "UTC" }).format(new Date(Date.UTC(y, m - 1, d)));
}

function eventEnd(event: EventSummary): string {
  return event.event_end_date && event.event_end_date > event.event_date ? event.event_end_date : event.event_date;
}

/** Alle Tage eines Termins (ISO), höchstens 31 – längere Termine zeigen keine Tagesauswahl. */
export function eventDays(event: EventSummary): string[] {
  const days: string[] = [];
  const end = eventEnd(event);
  const [y, m, d] = event.event_date.split("-").map(Number);
  for (let cursor = new Date(Date.UTC(y, m - 1, d)); days.length <= 31; cursor.setUTCDate(cursor.getUTCDate() + 1)) {
    const iso = cursor.toISOString().slice(0, 10);
    if (iso > end) break;
    days.push(iso);
  }
  return days.length > 31 ? [] : days;
}

export function CaptureDateEventField({
  events,
  query,
  onQueryChange,
  selectedEvent,
  date,
  today,
  onPick,
}: {
  /** null, solange die Termine laden (oder ohne Leserecht auf Termine). */
  events: EventSummary[] | null;
  query: string;
  onQueryChange: (value: string) => void;
  selectedEvent: EventSummary | null;
  date: string;
  today: string;
  onPick: (pick: CaptureDatePick, label: string) => void;
}) {
  const t = useTranslations("photos.captureCorrection");
  const locale = useLocale();
  const inputId = useId();
  const listId = useId();
  const helpId = useId();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [calendarOpen, setCalendarOpen] = useState(false);
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const calendarButtonRef = useRef<HTMLButtonElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  usePopupEscape(open, () => setOpen(false), listRef);

  const allEvents = useMemo(() => (events ?? []).filter((event) => !event.is_cancelled), [events]);
  const markedDays = useMemo(() => {
    const days = new Set<string>();
    for (const event of allEvents) {
      const list = eventDays(event);
      for (const day of list.length ? list : [event.event_date]) days.add(day);
    }
    return days;
  }, [allEvents]);

  const weekdayDate = (iso: string) => t("weekdayDate", { weekday: shortWeekday(iso, locale), date: formatDate(iso) });
  const range = (event: EventSummary) =>
    event.event_end_date && event.event_end_date > event.event_date
      ? t("eventRange", { from: formatDate(event.event_date), to: formatDate(event.event_end_date) })
      : weekdayDate(event.event_date);
  const eventSub = (event: EventSummary) => {
    const time = formatTimeValue(event.start_time);
    return [range(event), time || null, event.location || null].filter(Boolean).join(" · "); // i18n-ok: Trennzeichen
  };
  const eventSide = (event: EventSummary) => {
    const count = eventDays(event).length;
    return count > 1 ? t("eventDayCount", { count }) : "";
  };

  const trimmed = query.trim();
  const typedDate = trimmed ? parseDateInputValue(trimmed) || null : null;
  const needle = trimmed.toLocaleLowerCase(locale);

  const groups = (() => {
    const result: { key: string; label: string; options: Option[] }[] = [];
    const eventOption = (event: EventSummary, day?: string): Option => {
      const index = needle && !day ? event.title.toLocaleLowerCase(locale).indexOf(needle) : -1;
      return {
        key: `ev:${event.id}:${day ?? ""}`,
        kind: "event",
        title: event.title,
        hit: index >= 0 ? { pre: event.title.slice(0, index), match: event.title.slice(index, index + needle.length), post: event.title.slice(index + needle.length) } : undefined,
        sub: eventSub(event),
        side: eventSide(event),
        disabled: false,
        pick: () => onPick({ eventId: event.id, date: day ?? event.event_date, time: formatTimeValue(event.start_time) || null }, event.title),
      };
    };
    if (typedDate) {
      const future = typedDate > today;
      result.push({
        key: "date",
        label: t("groupDate"),
        options: [{
          key: `day:${typedDate}`,
          kind: "date",
          title: weekdayDate(typedDate),
          sub: future ? t("optionFuture") : t("optionDateOnly"),
          side: "",
          disabled: future,
          pick: () => onPick({ eventId: null, date: typedDate, time: null }, formatDate(typedDate)),
        }],
      });
      const onDay = allEvents.filter((event) => event.event_date <= typedDate && eventEnd(event) >= typedDate);
      if (onDay.length) result.push({ key: "on-day", label: t("groupEventsOnDay"), options: onDay.map((event) => eventOption(event, typedDate)) });
    } else if (needle) {
      const hits = allEvents
        .filter((event) => event.title.toLocaleLowerCase(locale).includes(needle) || (event.location ?? "").toLocaleLowerCase(locale).includes(needle))
        .sort((a, b) => b.event_date.localeCompare(a.event_date))
        .slice(0, SEARCH_LIMIT);
      if (hits.length) result.push({ key: "events", label: t("groupEvents"), options: hits.map((event) => eventOption(event)) });
    } else {
      const recent = allEvents
        .filter((event) => event.event_date <= today)
        .sort((a, b) => b.event_date.localeCompare(a.event_date))
        .slice(0, RECENT_LIMIT);
      if (recent.length) result.push({ key: "recent", label: t("groupRecent"), options: recent.map((event) => eventOption(event)) });
    }
    return result;
  })();

  const flat = groups.flatMap((group) => group.options);
  const activeIndex = flat.length ? Math.min(active, flat.length - 1) : -1;
  const noHits = open && !typedDate && !!needle && flat.length === 0;
  const listVisible = open && (flat.length > 0 || noHits);
  const optionId = (index: number) => `${listId}-option-${index}`;

  function choose(option: Option | undefined) {
    if (!option || option.disabled) return;
    option.pick();
    setOpen(false);
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setOpen(true);
      if (flat.length) setActive((activeIndex + (event.key === "ArrowDown" ? 1 : flat.length - 1)) % flat.length);
    } else if (event.key === "Home" && open && flat.length) {
      event.preventDefault();
      setActive(0);
    } else if (event.key === "End" && open && flat.length) {
      event.preventDefault();
      setActive(flat.length - 1);
    } else if (event.key === "Enter" && open && activeIndex >= 0) {
      event.preventDefault();
      choose(flat[activeIndex]);
    } else if (event.key === "Tab") {
      setOpen(false);
    }
  }

  let index = -1;
  return (
    <div className="field-stack capture-combo-field">
      <label className="field-label" htmlFor={inputId}>{t("comboLabel")}</label>
      <div className="capture-combo" ref={wrapperRef}>
        <div className={`capture-combo-input${listVisible ? " is-open" : ""}`}>
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d={typedDate ? "M4 6h16v14H4zM4 10h16M8 3v4M16 3v4M8 14h3" : "M11 18a7 7 0 100-14 7 7 0 000 14zM20 20l-4-4"} />
          </svg>
          <input
            ref={inputRef}
            id={inputId}
            className="capture-combo-text"
            role="combobox"
            aria-expanded={listVisible}
            aria-controls={listVisible ? listId : undefined}
            aria-autocomplete="list"
            aria-activedescendant={listVisible && activeIndex >= 0 ? optionId(activeIndex) : undefined}
            aria-describedby={helpId}
            autoComplete="off"
            placeholder={t("comboPlaceholder")}
            value={query}
            onChange={(event) => { onQueryChange(event.target.value); setOpen(true); setActive(0); }}
            onFocus={() => setOpen(true)}
            onKeyDown={onKeyDown}
          />
          {query ? (
            <button type="button" className="capture-combo-icon" aria-label={t("comboClear")} onClick={() => { onQueryChange(""); setOpen(true); setActive(0); inputRef.current?.focus(); }}>
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
            </button>
          ) : null}
          <button
            ref={calendarButtonRef}
            type="button"
            className="capture-combo-icon"
            aria-label={t("comboCalendar")}
            title={t("comboCalendar")}
            aria-haspopup="dialog"
            aria-expanded={calendarOpen}
            onClick={() => { setOpen(false); setCalendarOpen((current) => !current); }}
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M4 6h16v14H4zM4 10h16M8 3v4M16 3v4" /></svg>
          </button>
        </div>
        {listVisible ? (
          <div ref={listRef} className="capture-combo-list" id={listId} role="listbox" aria-label={t("comboSuggestions")}>
            {groups.map((group) => (
              <div key={group.key} role="group" aria-label={group.label}>
                <div className="capture-combo-group" aria-hidden="true">{group.label}</div>
                {group.options.map((option) => {
                  index += 1;
                  const current = index;
                  return (
                    <button
                      key={option.key}
                      type="button"
                      id={optionId(current)}
                      role="option"
                      tabIndex={-1}
                      aria-selected={current === activeIndex}
                      disabled={option.disabled}
                      className={`capture-combo-option${current === activeIndex ? " is-active" : ""}`}
                      onMouseEnter={() => setActive(current)}
                      onClick={() => { choose(option); inputRef.current?.focus(); }}
                    >
                      <span className={`capture-combo-option-icon capture-combo-option-icon-${option.kind}`} aria-hidden="true">
                        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
                          <path d={option.kind === "date" ? "M4 6h16v14H4zM4 10h16M8 3v4M16 3v4M8 14h3" : "M4 6h16v14H4zM4 10h16M8 3v4M16 3v4"} />
                        </svg>
                      </span>
                      <span className="capture-combo-option-main">
                        <span className="capture-combo-option-title">
                          {option.hit ? <>{option.hit.pre}<mark>{option.hit.match}</mark>{option.hit.post}</> : option.title}
                        </span>
                        <span className="capture-combo-option-sub">{option.sub}</span>
                      </span>
                      {option.side ? <span className="capture-combo-option-side num">{option.side}</span> : null}
                    </button>
                  );
                })}
              </div>
            ))}
            {noHits ? <div className="capture-combo-empty">{t("comboNoHits", { query: trimmed })}</div> : null}
            <div className="capture-combo-foot" aria-hidden="true">
              <span><kbd>↑</kbd> <kbd>↓</kbd> {t("comboHintMove")}</span>
              <span><kbd>{t("comboKeyEnter")}</kbd> {t("comboHintEnter")}</span>
              <span>{t("comboHintScope")}</span>
            </div>
          </div>
        ) : null}
        {calendarOpen ? (
          <DatePicker
            anchorRef={wrapperRef}
            returnFocusRef={calendarButtonRef}
            value={date || null}
            max={today}
            marked={markedDays}
            markedLabel={t("calendarHasEvent")}
            onSelect={(selected) => onPick({ eventId: null, date: selected, time: null }, formatDate(selected))}
            onClose={() => setCalendarOpen(false)}
          />
        ) : null}
      </div>
      <span className="field-help" id={helpId}>{t("comboHelp")}</span>
      {selectedEvent ? <ChosenEvent event={selectedEvent} sub={eventSub(selectedEvent)} /> : null}
    </div>
  );
}

function ChosenEvent({ event, sub }: { event: EventSummary; sub: string }) {
  const t = useTranslations("photos.captureCorrection");
  return (
    <div className="capture-chosen-event">
      <span className="capture-combo-option-icon capture-chosen-event-icon" aria-hidden="true">
        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M4 6h16v14H4zM4 10h16M8 3v4M16 3v4" /></svg>
      </span>
      <span className="capture-chosen-event-main">
        <strong>{event.title}</strong>
        <span className="muted">{sub}</span>
      </span>
      <Badge variant="info">{t("eventBadge")}</Badge>
    </div>
  );
}

/** «Welcher Tag?» bei mehrtägigen Terminen; Tage in der Zukunft sind gesperrt. */
export function CaptureDateDayPicker({ event, date, today, onChange }: { event: EventSummary; date: string; today: string; onChange: (day: string) => void }) {
  const t = useTranslations("photos.captureCorrection");
  const locale = useLocale();
  const days = eventDays(event);
  if (days.length < 2) return null;
  return (
    <div className="field-stack">
      <span className="field-label">{t("eventWhichDay")}</span>
      <div className="capture-days" role="group" aria-label={t("eventDayGroup")}>
        {days.map((day) => (
          <button key={day} type="button" className="capture-day" aria-pressed={day === date} disabled={day > today} onClick={() => onChange(day)}>
            {t("weekdayDayMonth", { weekday: shortWeekday(day, locale), date: formatDate(day).slice(0, 6) })}
          </button>
        ))}
      </div>
    </div>
  );
}
