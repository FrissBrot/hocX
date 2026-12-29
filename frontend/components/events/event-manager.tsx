"use client";

import { DocumentExportButton } from "@/components/documents/export-dialog";
import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import dynamic from "next/dynamic";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { CalendarLinkHint } from "@/components/connections/calendar-link-hint";
import { EventImportBatchesModal } from "@/components/events/event-import-batches-modal";
import { EventFreeImportDialog } from "@/components/events/event-free-import-dialog";
import { EventImportDialog } from "@/components/events/event-import-dialog";
import { EventIcon } from "@/components/events/event-icons";
import { useConfirmEventDelete } from "@/components/events/use-confirm-event-delete";
import { todayIso as localTodayIso } from "@/components/mobile/mobile-utils";
import { DocsLink, HelpPopover } from "@/components/ui/help-popover";
import { effectiveEndDate, eventLevel, fallbackTagColor, isoToUtcDate } from "@/components/events/event-utils";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { ClassificationBadge } from "@/components/ui/classification-badge";
import { EmptyState } from "@/components/ui/empty-state";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { computePopoverPosition, Popover, usePopoverDismiss } from "@/components/ui/popover";
import { SearchInput } from "@/components/ui/search-input";
import { Switch } from "@/components/ui/switch";
import { isHolidayEvent } from "@/lib/events/categories";
import { countsKey, type AttendanceSummaryItem } from "@/lib/attendance/api";
import { browserApiFetch } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";
import type { EventPageParams } from "@/lib/documents/event-export-filter";
import { useEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import { useInfiniteScroll } from "@/lib/hooks/use-infinite-scroll";
import { sortTagsByImportance, useTagConfig } from "@/lib/hooks/use-tag-config";
import { formatCycleName, getCycleYear, isEventInOrAfterCycleYear } from "@/lib/utils/cycle";
import { formatDateRange, toIntlLocale } from "@/lib/utils/format";
import { markdownToPlainText } from "@/lib/utils/markdown-text";
import { useEventSourceName } from "@/lib/integrations/hitobito-source";
import {
  CycleConfigSummary,
  EventSummary,
  ParticipantSummary,
} from "@/types/api";

// Erst beim Oeffnen laden.
const EventDialog = dynamic(() => import("@/components/events/event-dialog").then((m) => m.EventDialog), {
  ssr: false,
});
const EventCalendarModal = dynamic(
  () => import("@/components/events/event-calendar-modal").then((m) => m.EventCalendarModal),
  { ssr: false }
);

const PAGE_SIZE = 100;

type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

// Felder, die in der Terminzeile zusätzlich angezeigt werden können (Menü „Ansicht").
type RowFieldKey = "description" | "location" | "participant_count" | "special_counts" | "organizer_ids";

const DEFAULT_ROW_FIELDS: RowFieldKey[] = ["description", "location", "participant_count"];
const ROW_FIELDS_STORAGE_KEY = "hocx.events.rowFields";

function rowFieldOptions(t: TFunc): { key: RowFieldKey; label: string }[] {
  return [
    { key: "description", label: t("columns.description") },
    { key: "location", label: t("columns.location") },
    { key: "participant_count", label: t("columns.participantCount") },
    { key: "special_counts", label: t("columns.specialCounts") },
    { key: "organizer_ids", label: t("columns.organizers") },
  ];
}

type TimeFilter = "upcoming" | "all" | "past";

// Sidebar-Eintrag für Termine ohne Tag.
const NO_TAG_FILTER = "__no_tag__";
// Info-Termine «Ferien & Feiertage» (OpenHolidays, lib/events/categories.ts) als eigener Eintrag der Seitenleiste
const HOLIDAY_FILTER = "__holidays__";
const HOLIDAYS_HIDDEN_KEY = "hocx.events.hideHolidays";

// Zyklus-Filter: aktuelle Periode aller Zyklen oder nur eines bestimmten (Zyklus-ID).
const ALL_CYCLES_FILTER = "all";

type Props = {
  initialEvents: EventSummary[];
  availableParticipants?: ParticipantSummary[];
  tenantName?: string | null;
  /** Ohne meetings.edit: reine Leseansicht (keine Anlage-, Lösch-, Import- oder Bearbeiten-Aktionen). */
  canEdit?: boolean;
  canManageCycles?: boolean;
  canManageSettings?: boolean;
  /** photos.read bzw. time_markers.manage: Reiter «Aktivitäten» im Termin-Dialog. */
  canSeeActivities?: boolean;
  canManageActivities?: boolean;
  /** participants.read: Personen im Termin auswählen (sonst nur Namen der Eingetragenen, A-5) */
  canPickPeople?: boolean;
  /** finances.read mit Feature «finance»: Knopf «Abrechnung» im Termin-Dialog (1.16) */
  canSeeSettlement?: boolean;
  /** meetings.edit: «Einladung senden» im Termin-Dialog (1.19 D3) */
  canSendInvitation?: boolean;
  /** meetings.edit: Pendenzen aus früherem Termin übernehmen (1.20) */
  canTakeOverTodos?: boolean;
};

export function EventManager({
  initialEvents,
  availableParticipants = [],
  tenantName,
  canEdit = true,
  canManageCycles = false,
  canManageSettings = false,
  canSeeActivities = false,
  canManageActivities = false,
  canPickPeople = true,
  canSeeSettlement = false,
  canSendInvitation = false,
  canTakeOverTodos = false,
}: Props) {
  const t = useTranslations("events");
  const eventSourceName = useEventSourceName();
  const locale = useLocale();
  const ROW_FIELD_OPTIONS = useMemo(() => rowFieldOptions(t), [t]);
  const showToast = useToast();
  const confirmEventDelete = useConfirmEventDelete();
  const [events, setEvents] = useState(initialEvents);
  const [hasMore, setHasMore] = useState(initialEvents.length === PAGE_SIZE);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [search, setSearch] = useState("");
  const [tagFilter, setTagFilter] = useState("all");
  const [hideHolidays, setHideHolidays] = useState(false);
  const [timeFilter, setTimeFilter] = useState<TimeFilter>("all");
  const [rowFields, setRowFields] = useState<Set<RowFieldKey>>(() => new Set(DEFAULT_ROW_FIELDS));
  const [createDate, setCreateDate] = useState<string | null>(null);
  const [calendarOpen, setCalendarOpen] = useState(false);
  const [todayIso, setTodayIso] = useState("0000-01-01");
  const [detailEvent, setDetailEvent] = useState<EventSummary | null>(null);
  // Anwesenheit pro Termin (1.16): Zahlen je Termin ohne Namen und die eigene Rückmeldung
  const [attendanceSummary, setAttendanceSummary] = useState<Map<string, AttendanceSummaryItem>>(new Map());
  const attendanceIds = useMemo(
    () => events.filter((item) => item.attendance_enabled).map((item) => item.id).slice(0, 500),
    [events],
  );
  useEffect(() => {
    if (attendanceIds.length === 0) return;
    const params = new URLSearchParams();
    for (const id of attendanceIds) params.append("ids", id);
    let cancelled = false;
    browserApiFetch<AttendanceSummaryItem[]>(`/api/events/attendance-summary?${params.toString()}`)
      .then((items) => { if (!cancelled) setAttendanceSummary(new Map(items.map((item) => [item.event_id, item]))); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [attendanceIds]);
  // Link aus einer Benachrichtigung (?event=<id>) öffnet den Termin
  const searchParams = useSearchParams();
  const linkedEventId = searchParams?.get("event") ?? null;
  useEffect(() => {
    if (!linkedEventId) return;
    const linked = events.find((item) => item.id === linkedEventId);
    if (linked) setDetailEvent(linked);
    // nur beim Öffnen über den Link
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [linkedEventId]);
  const { tagConfig, updateTagColor, toggleTagImportant, renameTag } = useTagConfig();
  const eventFields = useEventFieldConfig();
  const [cycleConfigs, setCycleConfigs] = useState<CycleConfigSummary[]>([]);
  const [showEarlierPeriods, setShowEarlierPeriods] = useState(false);
  const [cycleFilter, setCycleFilter] = useState(ALL_CYCLES_FILTER);


  const [eventContextMenu, setEventContextMenu] = useState<{ x: number; y: number; event: EventSummary } | null>(null);

  const [viewMenuOpen, setViewMenuOpen] = useState(false);
  const viewMenuTriggerRef = useRef<HTMLButtonElement | null>(null);

  const [showImportModal, setShowImportModal] = useState(false);
  // Importe-Übersicht bzw. direkt die Rückfrage «Rückgängig» eines Stapels (1.19 I1)
  const [importBatches, setImportBatches] = useState<{ undoBatchId: string | null } | null>(null);
  // Freie Liste (Text oder Datei ohne hocX-Vorlage, 1.19 I2)
  const [showFreeImport, setShowFreeImport] = useState(false);

  useEffect(() => {
    // Lokales Datum (wie die mobile Ansicht), nicht UTC: sonst gilt zwischen 00:00 und 02:00
    // Schweizer Zeit noch der Vortag als «heute».
    setTodayIso(localTodayIso());
  }, []);

  // Zeilen-Ansicht ist eine reine Komfort-Einstellung pro Browser.
  useEffect(() => {
    try {
      const stored = window.localStorage.getItem(ROW_FIELDS_STORAGE_KEY);
      if (!stored) return;
      const parsed: unknown = JSON.parse(stored);
      if (Array.isArray(parsed)) {
        const allowed = new Set<string>(["description", "location", "participant_count", "special_counts", "organizer_ids"]);
        setRowFields(new Set(parsed.filter((key): key is RowFieldKey => typeof key === "string" && allowed.has(key))));
      }
    } catch {
      // Ohne Speicher gilt die Standardansicht.
    }
  }, []);

  useEffect(() => {
    browserApiFetch<CycleConfigSummary[]>("/api/cycle-configs")
      .then((configs) => setCycleConfigs(configs ?? []))
      .catch(() => setCycleConfigs([]));
  }, []);

  const eventContextMenuRef = useRef<HTMLDivElement | null>(null);

  usePopoverDismiss(!!eventContextMenu, () => setEventContextMenu(null), [eventContextMenuRef]);

  // Closing on scroll is specific to this point-anchored context menu (it doesn't reposition
  // itself the way an anchored popover would), so it stays a separate effect alongside the
  // shared outside-click/Escape dismissal above rather than being folded into usePopoverDismiss.
  useEffect(() => {
    if (!eventContextMenu) return;
    function onScroll() {
      setEventContextMenu(null);
    }
    document.addEventListener("scroll", onScroll, true);
    return () => document.removeEventListener("scroll", onScroll, true);
  }, [eventContextMenu]);

  const knownTags = useMemo(
    () =>
      Array.from(
        new Set(
          events
            .map((event) => (event.tag ?? "").trim())
            .filter((tag) => tag.length > 0)
        )
      ).sort((left, right) => left.localeCompare(right)),
    [events]
  );
  // Zyklen, deren aktuelle Periode gilt: standardmässig alle, im Filter wählbar ein einzelner.
  const activeCycles = useMemo(() => {
    const selected = cycleConfigs.filter((config) => cycleFilter === ALL_CYCLES_FILTER || config.id === cycleFilter);
    return (selected.length > 0 ? selected : cycleConfigs).map((config) => ({
      config,
      currentYear: getCycleYear(todayIso, config.reset_month, config.reset_day),
    }));
  }, [cycleConfigs, cycleFilter, todayIso]);

  // Ein Termin bleibt sichtbar, solange er nicht vollständig vor der aktuellen Periode liegt: aktuelle
  // und spätere Zyklen zeigt die Liste immer (auch mehrtägig überlappend oder ausdrücklich verknüpft).
  function isInCurrentOrLaterPeriod(event: EventSummary): boolean {
    if (activeCycles.length === 0) return true;
    return activeCycles.some(({ config, currentYear }) =>
      isEventInOrAfterCycleYear(event.event_date, effectiveEndDate(event), event.cycle_assignments, config, currentYear)
    );
  }

  // Basis für Sidebar-Zähler und Liste: nur der Zyklus-Filter, noch ohne Tag/Zeit/Suche.
  // Gemerkte Wahl «Ferien & Feiertage zeigen» (nur Komfort je Browser, ohne Speicher gilt «zeigen»)
  useEffect(() => {
    try {
      setHideHolidays(window.localStorage.getItem(HOLIDAYS_HIDDEN_KEY) === "1");
    } catch {
      // Speicher gesperrt (privates Fenster): Standard bleibt
    }
  }, []);

  function changeHideHolidays(hidden: boolean) {
    setHideHolidays(hidden);
    if (hidden && tagFilter === HOLIDAY_FILTER) setTagFilter("all");
    try {
      window.localStorage.setItem(HOLIDAYS_HIDDEN_KEY, hidden ? "1" : "0");
    } catch {
      // Speicher gesperrt: Wahl gilt nur für diese Ansicht
    }
  }

  const periodEvents = useMemo(
    () => (showEarlierPeriods ? events : events.filter((event) => isInCurrentOrLaterPeriod(event))).filter((event) => !hideHolidays || !isHolidayEvent(event)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [activeCycles, events, showEarlierPeriods, hideHolidays]
  );

  const tagCounts = useMemo(() => {
    const counts = new Map<string, number>();
    let untagged = 0;
    let holidays = 0;
    periodEvents.forEach((event) => {
      const tag = (event.tag ?? "").trim();
      if (isHolidayEvent(event)) holidays += 1;
      else if (tag) counts.set(tag, (counts.get(tag) ?? 0) + 1);
      else untagged += 1;
    });
    const tags = sortTagsByImportance(Array.from(counts.entries()), tagConfig, ([tag]) => tag);
    return { tags, untagged, holidays };
  }, [periodEvents, tagConfig]);

  // Verschwindet der gewählte Tag durch einen Zykluswechsel aus der Seitenleiste, wieder alle zeigen.
  useEffect(() => {
    if (tagFilter === "all") return;
    const stillListed =
      tagFilter === NO_TAG_FILTER ? tagCounts.untagged > 0
        : tagFilter === HOLIDAY_FILTER ? tagCounts.holidays > 0
          : tagCounts.tags.some(([tag]) => tag === tagFilter);
    if (!stillListed) setTagFilter("all");
  }, [tagCounts, tagFilter]);

  const upcomingCount = useMemo(() => events.filter((event) => effectiveEndDate(event) >= todayIso).length, [events, todayIso]);

  const filteredEvents = useMemo(() => {
    const query = search.trim().toLowerCase();
    return periodEvents
      .filter((event) => {
        const isPast = effectiveEndDate(event) < todayIso;
        if (timeFilter === "upcoming" && isPast) return false;
        if (timeFilter === "past" && !isPast) return false;
        const tag = (event.tag ?? "").trim();
        const holiday = isHolidayEvent(event);
        if (tagFilter === HOLIDAY_FILTER) {
          if (!holiday) return false;
        } else if (tagFilter === NO_TAG_FILTER ? tag !== "" || holiday : tagFilter !== "all" && tag !== tagFilter) {
          return false;
        }
        if (!query) {
          return true;
        }
        const haystack = `${event.title} ${event.tag ?? ""} ${event.description ?? ""} ${event.location ?? ""}`.toLowerCase();
        return haystack.includes(query);
      })
      .sort((left, right) => left.event_date.localeCompare(right.event_date) || left.title.localeCompare(right.title));
  }, [periodEvents, search, tagFilter, timeFilter, todayIso]);

  const monthFormatter = useMemo(
    () => new Intl.DateTimeFormat(toIntlLocale(locale), { month: "long", year: "numeric", timeZone: "UTC" }),
    [locale]
  );
  const weekdayFormatter = useMemo(
    () => new Intl.DateTimeFormat(toIntlLocale(locale), { weekday: "short", timeZone: "UTC" }),
    [locale]
  );
  const todayFormatter = useMemo(
    () => new Intl.DateTimeFormat(toIntlLocale(locale), { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" }),
    [locale]
  );

  const monthGroups = useMemo(() => {
    const groups: { key: string; label: string; items: EventSummary[] }[] = [];
    filteredEvents.forEach((event) => {
      const key = event.event_date.slice(0, 7);
      const last = groups[groups.length - 1];
      if (last && last.key === key) {
        last.items.push(event);
      } else {
        groups.push({ key, label: monthFormatter.format(isoToUtcDate(event.event_date)), items: [event] });
      }
    });
    return groups;
  }, [filteredEvents, monthFormatter]);

  // Die „Heute"-Linie trennt vergangene und kommende Termine, nur wenn beide sichtbar sind.
  const todayMarkerEventId = useMemo(() => {
    if (timeFilter !== "all") return null;
    const index = filteredEvents.findIndex((event) => effectiveEndDate(event) >= todayIso);
    return index > 0 ? filteredEvents[index].id : null;
  }, [filteredEvents, timeFilter, todayIso]);

  // Auf dem Desktop scrollt nur die Terminliste: sie reicht vom eigenen oberen Rand bis zum
  // Fensterende. Der Abstand nach oben hängt von Kopfzeile/Toolbar ab und wird deshalb gemessen.
  const eventListRef = useRef<HTMLDivElement | null>(null);
  const [eventListTop, setEventListTop] = useState<number | null>(null);
  useLayoutEffect(() => {
    const list = eventListRef.current;
    if (!list) return;
    function measure() {
      if (!list) return;
      setEventListTop(Math.round(list.getBoundingClientRect().top + window.scrollY));
    }
    measure();
    const observer = new ResizeObserver(measure);
    if (list.parentElement) observer.observe(list.parentElement);
    window.addEventListener("resize", measure);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [events.length === 0 && !hasMore]);

  // Beim ersten Anzeigen und nach jedem Filterwechsel (Tag, Zeit, Zyklus) so scrollen, dass die
  // „Heute"-Linie mit etwas Abstand oben steht: darunter die kommenden, darüber die vergangenen
  // Termine. Den Abstand liefert `scroll-margin-top` der Linie (globals.css).
  const todayMarkerRef = useRef<HTMLDivElement | null>(null);
  const scrolledFilterKeyRef = useRef<string | null>(null);
  // Datum und Zyklen kommen erst nach dem ersten Rendern an und zählen deshalb ebenfalls als Wechsel.
  const scrollFilterKey = `${todayIso}|${cycleConfigs.length}|${tagFilter}|${timeFilter}|${showEarlierPeriods}|${cycleFilter}`;
  useLayoutEffect(() => {
    const list = eventListRef.current;
    // Erst nach dem Messen, sonst hat die Liste noch keine Höhenbegrenzung.
    if (scrolledFilterKeyRef.current === scrollFilterKey || eventListTop === null || !list) return;
    if (filteredEvents.length === 0) return;
    scrolledFilterKeyRef.current = scrollFilterKey;
    const marker = todayMarkerEventId ? todayMarkerRef.current : null;
    const listScrolls = list.scrollHeight > list.clientHeight;
    if (marker) {
      if (listScrolls) {
        // Desktop: nur die Liste scrollt, nicht die Seite.
        const margin = parseFloat(window.getComputedStyle(marker).scrollMarginTop) || 0;
        const offset = marker.getBoundingClientRect().top - list.getBoundingClientRect().top + list.scrollTop;
        list.scrollTop = Math.max(0, offset - margin);
      } else {
        marker.scrollIntoView({ block: "start" });
      }
    } else if (listScrolls) {
      // Ohne Linie: nur Vergangenes → ans Ende (neueste zuerst sichtbar), sonst an den Anfang.
      const allPast = timeFilter !== "upcoming" && filteredEvents.every((event) => effectiveEndDate(event) < todayIso);
      list.scrollTop = allPast ? list.scrollHeight : 0;
    }
  }, [scrollFilterKey, todayMarkerEventId, eventListTop, filteredEvents, timeFilter, todayIso]);

  function renderTodayMarker() {
    return (
      <div ref={todayMarkerRef} className="event-today-marker">
        <span>{t("list.today", { date: todayFormatter.format(isoToUtcDate(todayIso)) })}</span>
      </div>
    );
  }

  function tagColor(tag: string): string {
    return tagConfig[tag]?.color ?? fallbackTagColor(tag);
  }

  const hasActiveFilter = tagFilter !== "all" || search.trim().length > 0;
  // Export-Dialog übernimmt die Filter der Seite als Vorbelegung (lib/documents/event-export-filter.ts)
  const exportContext = {
    documentType: "events",
    params: {
      time: timeFilter,
      tag: tagFilter,
      hide_holidays: hideHolidays,
      cycle: showEarlierPeriods || cycleConfigs.length === 0 ? "" : cycleFilter,
      search: search.trim(),
    } satisfies EventPageParams,
  };

  function resetFilters() {
    setTagFilter("all");
    setSearch("");
  }

  function filterSummary(): string {
    const count = filteredEvents.length;
    const query = search.trim();
    const tag = tagFilter === NO_TAG_FILTER ? t("noTag") : tagFilter === HOLIDAY_FILTER ? t("holidays.label") : tagFilter;
    if (tagFilter !== "all" && query) return t("list.summaryTagQuery", { count, tag, query });
    if (tagFilter !== "all") return t("list.summaryTag", { count, tag });
    return t("list.summaryQuery", { count, query });
  }

  function openCreate(date?: string) {
    setCreateDate(date ?? todayIso);
  }

  // Je Termin die Nummer der letzten Anfrage: eine ältere Antwort überschreibt nie einen neueren Stand.
  const updateSeqRef = useRef<Map<string, number>>(new Map());

  async function updateEventDetail(eventId: string, patch: Partial<EventSummary>): Promise<boolean> { // i18n-ok: TS-Generic-Signatur, kein UI-Text
    const previous = events.find((event) => event.id === eventId) ?? null;
    const seq = (updateSeqRef.current.get(eventId) ?? 0) + 1;
    updateSeqRef.current.set(eventId, seq);
    setEvents((current) => current.map((event) => (event.id === eventId ? { ...event, ...patch } : event)));
    try {
      const updated = await browserApiFetch<EventSummary>(`/api/events/${eventId}`, {
        method: "PATCH",
        body: JSON.stringify(patch),
      });
      if (updateSeqRef.current.get(eventId) !== seq) return true;
      setEvents((current) => current.map((event) => (event.id === eventId ? updated : event)));
      // Nur die Zyklen aus dem Server-Stand übernehmen (wandern beim Datumswechsel mit); übrige
      // Felder bleiben lokal, damit langsame Antworten keine laufende Eingabe überschreiben.
      setDetailEvent((current) =>
        current && current.id === eventId ? { ...current, cycle_assignments: updated.cycle_assignments } : current
      );
      return true;
    } catch (error) {
      if (previous && updateSeqRef.current.get(eventId) === seq) {
        setEvents((current) => current.map((event) => (event.id === eventId ? previous : event)));
      }
      showToast(error instanceof Error ? error.message : t("toasts.eventUpdateFailed"), "error");
      return false;
    }
  }

  function organizerNames(ids: string[] | null | undefined): string | null {
    if (!ids || ids.length === 0) return null;
    const names = ids
      .map((id) => availableParticipants.find((p) => p.id === id)?.display_name)
      .filter(Boolean);
    return names.length ? names.join(", ") : t("selectedCount", { count: ids.length });
  }

  async function deleteEvent(eventId: string): Promise<boolean> {
    const title = events.find((event) => event.id === eventId)?.title ?? null;
    const ok = await confirmEventDelete(eventId, title);
    if (!ok) return false;
    try {
      await browserApiFetch(`/api/events/${eventId}`, { method: "DELETE" });
      setEvents((current) => current.filter((event) => event.id !== eventId));
      showToast(t("toasts.deleted"), "success");
      return true;
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("toasts.deleteFailed"), "error");
      return false;
    }
  }

  async function toggleCancelled(item: EventSummary) {
    const nextValue = !item.is_cancelled;
    setEvents((current) => current.map((event) => (event.id === item.id ? { ...event, is_cancelled: nextValue } : event)));
    try {
      await browserApiFetch<EventSummary>(`/api/events/${item.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_cancelled: nextValue }),
      });
    } catch (error) {
      setEvents((current) => current.map((event) => (event.id === item.id ? { ...event, is_cancelled: item.is_cancelled } : event)));
      showToast(error instanceof Error ? error.message : t("toasts.eventUpdateFailed"), "error");
    }
  }

  function openEventContextMenu(nativeEvent: React.MouseEvent, item: EventSummary) {
    nativeEvent.preventDefault();
    nativeEvent.stopPropagation();
    setEventContextMenu({ x: nativeEvent.clientX, y: nativeEvent.clientY, event: item });
  }

  async function loadMore() {
    setIsLoadingMore(true);
    try {
      const next = await browserApiFetch<EventSummary[]>(`/api/events?skip=${events.length}&limit=${PAGE_SIZE}`);
      setEvents((current) => [...current, ...next]);
      setHasMore(next.length === PAGE_SIZE);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("toasts.loadMoreFailed"), "error");
    } finally {
      setIsLoadingMore(false);
    }
  }

  // Suche und Filter wirken nur auf geladene Termine - auf Wunsch alle nachladen.
  async function loadAll() {
    setIsLoadingMore(true);
    try {
      const all: EventSummary[] = [];
      for (let skip = 0; ; skip += 500) {
        const page = await browserApiFetch<EventSummary[]>(`/api/events?skip=${skip}&limit=500`);
        all.push(...page);
        if (page.length < 500) break;
      }
      setEvents(all);
      setHasMore(false);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("toasts.loadMoreFailed"), "error");
    } finally {
      setIsLoadingMore(false);
    }
  }

  const loadMoreSentinelRef = useInfiniteScroll({
    hasMore,
    isLoading: isLoadingMore,
    onLoadMore: () => void loadMore(),
  });

  function toggleRowField(key: RowFieldKey) {
    setRowFields((current) => {
      const next = new Set(current);
      if (next.has(key)) {
        next.delete(key);
      } else {
        next.add(key);
      }
      try {
        window.localStorage.setItem(ROW_FIELDS_STORAGE_KEY, JSON.stringify(Array.from(next)));
      } catch {
        // Nicht speicherbar (z. B. privates Fenster): Einstellung gilt nur für diese Sitzung.
      }
      return next;
    });
  }

  function renderEventRow(item: EventSummary, isFirstInMonth: boolean) {
    const isPast = effectiveEndDate(item) < todayIso;
    const tag = (item.tag ?? "").trim();
    const startDate = isoToUtcDate(item.event_date);
    const organizers = rowFields.has("organizer_ids") ? organizerNames(item.organizer_ids) : null;
    const participantCount = item.participant_count ?? 0;
    const rowClass = `event-list-row${isPast ? " event-list-row-past" : ""}${item.is_cancelled ? " event-list-row-cancelled" : ""}`;

    return (
      <Fragment key={item.id}>
        {item.id === todayMarkerEventId && !isFirstInMonth ? renderTodayMarker() : null}
        <div className={rowClass} onClick={() => setDetailEvent(item)} onContextMenu={canEdit ? (event) => openEventContextMenu(event, item) : undefined}>
          <div className="event-date-tile" aria-hidden="true">
            <span className="event-date-tile-weekday">{weekdayFormatter.format(startDate).replace(/\.$/, "")}</span>
            <span className="event-date-tile-day num">{startDate.getUTCDate()}</span>
          </div>
          <div className="event-list-row-body">
            <button
              type="button"
              className="event-list-row-title"
              onClick={(clickEvent) => {
                clickEvent.stopPropagation();
                setDetailEvent(item);
              }}
            >
              {item.title}
            </button>
            <div className="event-list-row-meta">
              {tag ? (
                <span className="badge event-tag-badge" style={{ "--tag-color": tagColor(tag) } as React.CSSProperties}>
                  <span className="badge-dot" />
                  {tag}
                </span>
              ) : null}
              {item.is_cancelled ? <Badge variant="danger">{t("columns.cancelled")}</Badge> : null}
              {/* Klassifizierung (K6): Marke nur abweichend vom Standard «intern» */}
              {eventLevel(item) !== 1 ? <ClassificationBadge level={eventLevel(item)} /> : null}
              {item.integration_source?.provider === "hitobito" && item.integration_source.managed ? <Badge variant="info">{t("hitobito.listBadge", { source: eventSourceName(item.integration_source) })}</Badge> : null}
              {isHolidayEvent(item) ? <Badge variant="info">{t("holidays.label")}</Badge> : null}
              {item.event_end_date && item.event_end_date !== item.event_date ? (
                <span className="event-list-meta-item">{formatDateRange(item.event_date, item.event_end_date)}</span>
              ) : null}
              {rowFields.has("description") && item.description ? (
                <span className="event-list-meta-item event-list-meta-description">{markdownToPlainText(item.description)}</span>
              ) : null}
              {rowFields.has("location") && item.location ? (
                <span className="event-list-meta-item">
                  <EventIcon name="pin" width={14} height={14} />
                  {item.location}
                </span>
              ) : null}
              {organizers ? (
                <span className="event-list-meta-item">
                  <EventIcon name="user" width={14} height={14} />
                  {organizers}
                </span>
              ) : null}
            </div>
          </div>
          <div className="event-list-row-aside">
            {rowFields.has("special_counts")
              ? (["spezial_count1", "spezial_count2", "spezial_count3"] as const)
                  .filter((field) => !eventFields.hidden(field) && item[field] !== null && item[field] !== undefined)
                  .map((field) => {
                    const name = eventFields.label(field, t(`detailForm.specialCount${field.slice(-1)}Label`));
                    return (
                      <span key={field} className="event-list-count num" title={name}>
                        <span className="visually-hidden">{name}:</span>
                        {item[field]}
                      </span>
                    );
                  })
              : null}
            {attendanceSummary.get(item.id) ? (() => {
              const summary = attendanceSummary.get(item.id)!;
              const counts = countsKey(summary.counts, summary.closed);
              return (
                <span className="event-list-count num" title={t("attendance.tab")}>
                  {t(`attendance.counts.${counts.key}`, counts.values)}
                  {summary.invited ? (
                    <Badge variant={summary.my_rsvp === "accepted" ? "success" : summary.my_rsvp === "declined" ? "warning" : "neutral"}>
                      {summary.my_rsvp === "accepted" ? t("attendance.rsvpAccepted") : summary.my_rsvp === "declined" ? t("attendance.rsvpDeclined") : t("attendance.rsvpOpen")}
                    </Badge>
                  ) : null}
                </span>
              );
            })() : null}
            {rowFields.has("participant_count") && participantCount > 0 ? (
              <span className="event-list-count num" title={t("columns.participantCount")}>
                <EventIcon name="users" width={15} height={15} />
                {participantCount}
              </span>
            ) : null}
            <ActionMenu
              items={
                canEdit
                  ? [
                      { label: t("list.open"), onClick: () => setDetailEvent(item) },
                      {
                        label: item.is_cancelled ? t("contextMenu.uncancel") : t("contextMenu.markCancelled"),
                        onClick: () => void toggleCancelled(item),
                      },
                      { label: t("delete"), onClick: () => void deleteEvent(item.id), danger: true },
                    ]
                  : [{ label: t("list.open"), onClick: () => setDetailEvent(item) }]
              }
            />
          </div>
        </div>
      </Fragment>
    );
  }

  function openImportModal() {
    setShowImportModal(true);
  }

  const hasNoEvents = events.length === 0 && !hasMore;

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("pageTitle")}</h1>
          <p className="muted">
            {hasNoEvents ? t("pageDescriptionEmpty") : t("pageSummary", { upcoming: upcomingCount })}
          </p>
          <CalendarLinkHint kind="events" />
        </div>
        {hasNoEvents ? null : (
          <div className="event-header-actions">
            <button type="button" className="button-secondary button-ghost event-calendar-button" onClick={() => setCalendarOpen(true)}>
              <EventIcon name="calendar" />
              {t("calendar.open")}
            </button>
            <div className="event-button-group">
              {canEdit ? (
                <button type="button" className="button-secondary button-ghost" onClick={openImportModal} data-help-id="events.import">
                  <EventIcon name="upload" />
                  {t("csvImport")}
                </button>
              ) : null}
              <DocumentExportButton className="button-secondary button-ghost" label={t("export")} context={exportContext} />
            </div>
            {canEdit ? (
              <button type="button" className="button-primary event-new-button" onClick={() => openCreate()}>
                <EventIcon name="plus" />
                {t("newEvent")}
              </button>
            ) : null}
          </div>
        )}
      </div>

      {hasNoEvents ? (
        <EmptyState
          title={t("emptyState.title")}
          description={t("emptyState.description")}
          actions={
            <>
              {canEdit ? (
                <button type="button" className="button-primary" onClick={() => openCreate()}>
                  {t("emptyState.add")}
                </button>
              ) : null}
              <DocsLink page="termine">{t("help.docsLink")}</DocsLink>
              <DocsLink page="verknuepfungen">{t("help.calendarDocsLink")}</DocsLink>
            </>
          }
          hint={t("emptyState.hint")}
        />
      ) : (
        <div className="event-layout">
          <aside className="event-tag-sidebar" aria-label={t("tagSidebar.title")}>
            <div className="event-tag-sidebar-title">{t("tagSidebar.title")}</div>
            <div className="event-tag-sidebar-list">
              <button
                type="button"
                className={`event-tag-sidebar-item${tagFilter === "all" ? " event-tag-sidebar-item-active" : ""}`}
                aria-pressed={tagFilter === "all"}
                onClick={() => setTagFilter("all")}
              >
                <span className="event-tag-dot event-tag-dot-all" />
                <span className="event-tag-sidebar-label">{t("tagSidebar.all")}</span>
                <span className="event-tag-sidebar-count num">{periodEvents.length}</span>
              </button>
              {tagCounts.tags.map(([tag, count]) => {
                const important = !!tagConfig[tag]?.important;
                return (
                  <div
                    key={tag}
                    className={`event-tag-sidebar-row${tagFilter === tag ? " event-tag-sidebar-row-active" : ""}${important ? " event-tag-sidebar-row-important" : ""}`}
                  >
                    <button
                      type="button"
                      className={`event-tag-sidebar-item${tagFilter === tag ? " event-tag-sidebar-item-active" : ""}`}
                      aria-pressed={tagFilter === tag}
                      onClick={() => setTagFilter(tag)}
                    >
                      <span className="event-tag-dot" style={{ "--tag-color": tagColor(tag) } as React.CSSProperties} />
                      <span className="event-tag-sidebar-label">{tag}</span>
                      <span className="event-tag-sidebar-count num">{count}</span>
                    </button>
                    {canEdit ? (
                    <button
                      type="button"
                      className="event-tag-star"
                      aria-pressed={important}
                      aria-label={important ? t("tagSidebar.unmarkImportant") : t("tagSidebar.markImportant")}
                      title={important ? t("tagSidebar.unmarkImportant") : t("tagSidebar.markImportant")}
                      onClick={() => void toggleTagImportant(tag)}
                    >
                      <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
                        <path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z" />
                      </svg>
                    </button>
                    ) : null}
                  </div>
                );
              })}
              {tagCounts.untagged > 0 && (
                <button
                  type="button"
                  className={`event-tag-sidebar-item${tagFilter === NO_TAG_FILTER ? " event-tag-sidebar-item-active" : ""}`}
                  aria-pressed={tagFilter === NO_TAG_FILTER}
                  onClick={() => setTagFilter(NO_TAG_FILTER)}
                >
                  <span className="event-tag-dot event-tag-dot-none" />
                  <span className="event-tag-sidebar-label">{t("noTag")}</span>
                  <span className="event-tag-sidebar-count num">{tagCounts.untagged}</span>
                </button>
              )}
              {tagCounts.holidays > 0 && (
                <button
                  type="button"
                  className={`event-tag-sidebar-item${tagFilter === HOLIDAY_FILTER ? " event-tag-sidebar-item-active" : ""}`}
                  aria-pressed={tagFilter === HOLIDAY_FILTER}
                  onClick={() => setTagFilter(HOLIDAY_FILTER)}
                >
                  <span className="event-tag-dot event-tag-dot-holiday" />
                  <span className="event-tag-sidebar-label">{t("holidays.label")}</span>
                  <span className="event-tag-sidebar-count num">{tagCounts.holidays}</span>
                </button>
              )}
            </div>
            {hideHolidays || tagCounts.holidays > 0 ? (
              <div className="event-holiday-toggle">
                <Switch
                  className="event-holiday-switch"
                  checked={!hideHolidays}
                  onChange={(shown) => changeHideHolidays(!shown)}
                  label={t("holidays.show")}
                />
                <HelpPopover topic={t("holidays.label")}>{t("holidays.sourceHelp")}</HelpPopover>
              </div>
            ) : null}
          </aside>

          <div className="event-main">
            <div className="event-toolbar">
              <div className="event-toolbar-search">
                <SearchInput value={search} onChange={setSearch} placeholder={t("searchPlaceholder")} />
              </div>
              <FilterTabs<TimeFilter>
                options={[
                  { value: "upcoming", label: t("timeFilter.upcoming") },
                  { value: "all", label: t("timeFilter.all") },
                  { value: "past", label: t("timeFilter.past") },
                ]}
                value={timeFilter}
                onChange={setTimeFilter}
              />
              <button
                ref={viewMenuTriggerRef}
                type="button"
                className={`button-secondary button-ghost event-view-trigger${viewMenuOpen ? " event-view-trigger-open" : ""}`}
                onClick={() => setViewMenuOpen((value) => !value)}
                aria-haspopup="menu"
                aria-expanded={viewMenuOpen}
              >
                <EventIcon name="sliders" />
                {t("view")}
              </button>
              <Popover
                open={viewMenuOpen}
                onOpenChange={setViewMenuOpen}
                anchorRef={viewMenuTriggerRef}
                align="end"
                className="mini-menu-popover-portal event-view-popover"
              >
                {cycleConfigs.length > 0 && (
                  <div className="mini-menu-section">
                    <div className="mini-menu-section-title">
                      {t("filterSection")}
                      <HelpPopover topic={t("showEarlierPeriods")} docs={{ page: "zyklen", anchor: "aktueller-zyklus" }}>
                        {t("help.currentCycle")}
                      </HelpPopover>
                    </div>
                    <label className="mini-menu-option mini-menu-switch-option">
                      <span>{t("showEarlierPeriods")}</span>
                      <input
                        type="checkbox"
                        className="mini-menu-switch-input"
                        checked={showEarlierPeriods}
                        onChange={(event) => setShowEarlierPeriods(event.target.checked)}
                      />
                      <span className="mini-menu-switch" aria-hidden="true" />
                    </label>
                  </div>
                )}
                {cycleConfigs.length > 1 && !showEarlierPeriods && (
                  <div className="mini-menu-section" role="radiogroup" aria-label={t("cycleFilter.title")}>
                    <div className="mini-menu-section-title">{t("cycleFilter.title")}</div>
                    <button
                      type="button"
                      role="radio"
                      aria-checked={cycleFilter === ALL_CYCLES_FILTER}
                      className={`mini-menu-option${cycleFilter === ALL_CYCLES_FILTER ? " mini-menu-option-active" : ""}`}
                      onClick={() => setCycleFilter(ALL_CYCLES_FILTER)}
                    >
                      <span>{t("cycleFilter.all")}</span>
                    </button>
                    {cycleConfigs.map((config) => (
                      <button
                        key={config.id}
                        type="button"
                        role="radio"
                        aria-checked={cycleFilter === config.id}
                        className={`mini-menu-option${cycleFilter === config.id ? " mini-menu-option-active" : ""}`}
                        onClick={() => setCycleFilter(config.id)}
                      >
                        <span>{config.name}</span>
                        <span className="mini-menu-option-subtle">
                          {formatCycleName(config.name_pattern, getCycleYear(todayIso, config.reset_month, config.reset_day))}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
                <div className="mini-menu-section">
                  <div className="mini-menu-section-title">{t("rowFieldsSection")}</div>
                  {ROW_FIELD_OPTIONS.map((option) => (
                    <label key={option.key} className="mini-menu-option mini-menu-switch-option">
                      <span>{option.label}</span>
                      <input
                        type="checkbox"
                        className="mini-menu-switch-input"
                        checked={rowFields.has(option.key)}
                        onChange={() => toggleRowField(option.key)}
                      />
                      <span className="mini-menu-switch" aria-hidden="true" />
                    </label>
                  ))}
                </div>
              </Popover>
            </div>

            {hasMore && (hasActiveFilter || timeFilter !== "all") ? (
              <div className="event-filter-summary" role="status">
                <span>{t("list.partialLoaded", { count: events.length })}</span>
                <button type="button" className="event-link-button" onClick={() => void loadAll()} disabled={isLoadingMore}>
                  {isLoadingMore ? t("loadingMore") : t("list.loadAll")}
                </button>
              </div>
            ) : null}

            {hasActiveFilter && filteredEvents.length > 0 && (
              <div className="event-filter-summary">
                <span>{filterSummary()}</span>
                <button type="button" className="event-link-button" onClick={resetFilters}>
                  {t("list.resetFilters")}
                </button>
              </div>
            )}

            <div
              ref={eventListRef}
              className="event-list"
              style={eventListTop !== null ? ({ "--event-list-top": `${eventListTop}px` } as React.CSSProperties) : undefined}
            >
              {monthGroups.length === 0 ? (
                <div className="event-list-empty">
                  <strong className="event-list-empty-title">{t("list.emptyTitle")}</strong>
                  {hasActiveFilter || timeFilter !== "all" ? (
                    <button
                      type="button"
                      className="event-link-button"
                      onClick={() => {
                        resetFilters();
                        setTimeFilter("all");
                      }}
                    >
                      {t("list.resetFilters")}
                    </button>
                  ) : null}
                </div>
              ) : (
                monthGroups.map((group) => (
                  <section key={group.key} className="event-month-group">
                    {/* Beginnt der Monat mit dem ersten kommenden Termin, steht „Heute" vor der Monatsüberschrift. */}
                    {group.items[0].id === todayMarkerEventId ? renderTodayMarker() : null}
                    <h2 className="event-month-heading">
                      {group.label}
                      <span className="event-month-count">{t("list.monthCount", { count: group.items.length })}</span>
                    </h2>
                    {group.items.map((item, index) => renderEventRow(item, index === 0))}
                  </section>
                ))
              )}
              {hasMore && (
                <div className="load-more-row" ref={loadMoreSentinelRef}>
                  {isLoadingMore ? (
                    <span className="muted">{t("loadingMore")}</span>
                  ) : (
                    <button type="button" className="button-secondary button-ghost" onClick={() => void loadMore()}>
                      {t("loadMore", { count: events.length })}
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {showImportModal ? (
        <EventImportDialog
          open
          onClose={() => setShowImportModal(false)}
          onShowBatches={() => {
            setShowImportModal(false);
            setImportBatches({ undoBatchId: null });
          }}
          onFreeImport={() => {
            setShowImportModal(false);
            setShowFreeImport(true);
          }}
          onImported={(result) => {
            setEvents((current) => [...result.events, ...current]);
            setShowImportModal(false);
          }}
          onUndo={(batchId) => setImportBatches({ undoBatchId: batchId })}
        />
      ) : null}

      {showFreeImport ? (
        <EventFreeImportDialog
          open
          onClose={() => setShowFreeImport(false)}
          onImported={(result) => {
            setEvents((current) => [...result.events, ...current]);
            setShowFreeImport(false);
          }}
          onUndo={(batchId) => setImportBatches({ undoBatchId: batchId })}
        />
      ) : null}

      {importBatches ? (
        <EventImportBatchesModal
          open
          undoBatchId={importBatches.undoBatchId}
          onClose={() => setImportBatches(null)}
          onUndone={(result) => {
            const deleted = new Set(result.deleted_ids);
            setEvents((current) => current.filter((event) => !deleted.has(event.id)));
            if (importBatches.undoBatchId) setImportBatches(null);
          }}
        />
      ) : null}

      {calendarOpen ? (
        <EventCalendarModal
          open
          onClose={() => setCalendarOpen(false)}
          events={events}
          todayIso={todayIso}
          tagColor={tagColor}
          onOpenEvent={setDetailEvent}
          onCreateForDate={(iso) => openCreate(iso)}
        />
      ) : null}

      {createDate !== null || detailEvent ? (
        <EventDialog
          open
          event={detailEvent}
          initialDate={createDate ?? todayIso}
          onClose={() => {
            setCreateDate(null);
            setDetailEvent(null);
          }}
          allowEndDate
          availableParticipants={availableParticipants}
          knownEventTags={knownTags}
          tagConfig={tagConfig}
          onTagColorChange={updateTagColor}
          onTagRename={renameTag}
          cycleConfigs={cycleConfigs}
          readOnly={!canEdit}
          canManageCycles={canManageCycles}
          fieldSettingsHref={canManageSettings ? "/tenant-settings/events" : null}
          canSeeActivities={canSeeActivities}
          canPickPeople={canPickPeople}
          canManageActivities={canManageActivities}
          canSeeSettlement={canSeeSettlement}
          canSendInvitation={canSendInvitation}
          canTakeOverTodos={canTakeOverTodos}
          onCreated={(saved) => {
            setEvents((current) => [saved, ...current]);
            // Derselbe Dialog arbeitet mit dem neuen Termin weiter (Autosave).
            setCreateDate(null);
            setDetailEvent(saved);
          }}
          onClassificationChanged={(saved) => {
            setEvents((current) => current.map((event) => (event.id === saved.id ? saved : event)));
            setDetailEvent((current) => (current && current.id === saved.id ? { ...current, classification: saved.classification, classification_min: saved.classification_min } : current));
          }}
          onUpdate={(patch) => {
            if (!detailEvent) return true;
            const eventId = detailEvent.id;
            // Nur in den noch offenen Termin übernehmen (verspätetes Speichern nach einem Wechsel).
            setDetailEvent((current) => (current && current.id === eventId ? { ...current, ...patch } : current));
            return updateEventDetail(eventId, patch);
          }}
          onDelete={
            canEdit && detailEvent
              ? async () => {
                  const eventId = detailEvent.id;
                  if (await deleteEvent(eventId)) setDetailEvent((current) => (current?.id === eventId ? null : current));
                }
              : undefined
          }
        />
      ) : null}


      {eventContextMenu && typeof document !== "undefined" && createPortal(
        <div
          ref={eventContextMenuRef}
          id="event-context-menu-portal"
          className="mini-menu-popover-portal"
          style={computePopoverPosition(new DOMRect(eventContextMenu.x, eventContextMenu.y, 0, 0), "start", 6, { minWidth: 220, estimatedHeight: 80 })}
          role="menu"
        >
          <button
            type="button"
            className="mini-menu-option"
            onClick={() => {
              void toggleCancelled(eventContextMenu.event);
              setEventContextMenu(null);
            }}
          >
            {eventContextMenu.event.is_cancelled ? t("contextMenu.uncancel") : t("contextMenu.markCancelled")}
          </button>
        </div>,
        document.body
      )}
    </div>
  );
}
