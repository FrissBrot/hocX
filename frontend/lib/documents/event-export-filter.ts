// Filter des Termin-Exports (Termine › Export, 1.11). Rechnet im Browser dieselbe Auswahl wie der
// Server (backend/app/services/event_filter.py: event_matches_export_filter), damit Zähler, Liste
// und Export (PDF, CSV, Excel, Kalender) übereinstimmen. Gesendet wird der Filter als Seitenkontext
// `export_filter` (Schema: backend/app/documents/catalog.py::EventExportFilter).
import { primaryCycleId } from "@/lib/cycles/primary";
import { isHolidayEvent } from "@/lib/events/categories";
import { getCycleYear } from "@/lib/utils/cycle";
import type { CycleConfigSummary, EventSummary } from "@/types/api";

export type EventRangeMode = "all" | "upcoming" | "past" | "custom";
export type EventHolidayMode = "exclude" | "include" | "only";
export type EventCategoryCode = "camp" | "group_session" | "leader_event" | "other";

/** Feste Kategorie-IDs (baseline_lookup_data.sql); «Ferien & Feiertage» (5) hat eine eigene Auswahl. */
export const EVENT_CATEGORY_CODES: Record<number, EventCategoryCode> = { 1: "camp", 2: "group_session", 3: "leader_event", 4: "other" };

/** Zyklusauswahl: "" = keine, "current" = aktuelle Periode aller Zyklen, sonst `<Zyklus-ID>|<Versatz>`. */
export const CURRENT_CYCLES = "current";

export type EventExportFilter = {
  range: EventRangeMode;
  /** ISO, nur bei range = "custom" */
  date_from: string;
  date_to: string;
  cycle: string;
  tags: string[];
  untagged: boolean;
  categories: EventCategoryCode[];
  holidays: EventHolidayMode;
  include_cancelled: boolean;
  query: string;
  exclude_ids: string[];
};

/** Aktive Filter der Terminseite (event-manager.tsx), als Seitenkontext übergeben. */
export type EventPageParams = {
  time?: "upcoming" | "all" | "past";
  /** "all", "__no_tag__", "__holidays__" oder ein Tag */
  tag?: string;
  /** Ferien & Feiertage auf der Seite ausgeblendet */
  hide_holidays?: boolean;
  /** "" = alle Perioden, "all" = aktuelle Periode aller Zyklen, sonst Zyklus-ID (aktuelle Periode) */
  cycle?: string;
  search?: string;
};

export const NO_TAG_PAGE_FILTER = "__no_tag__";
export const HOLIDAY_PAGE_FILTER = "__holidays__";

/** Die Seite hat keinen Zyklus übergeben (z. B. Jahreskalender): dann gilt der Hauptzyklus. */
export function pageSetsCycle(pageParams: Record<string, unknown> = {}): boolean {
  return typeof (pageParams as EventPageParams).cycle === "string";
}

/** Aktuelle Periode des Hauptzyklus (Einrichtung 1.11), "" ohne Jahreszyklus. */
export function primaryCycleSelection(configs: readonly Pick<CycleConfigSummary, "id" | "is_primary">[]): string {
  const id = primaryCycleId(configs);
  return id ? `${id}|0` : "";
}

export function initialEventExportFilter(
  pageParams: Record<string, unknown> = {},
  configs: readonly Pick<CycleConfigSummary, "id" | "is_primary">[] = [],
): EventExportFilter {
  const page = pageParams as EventPageParams;
  const tag = typeof page.tag === "string" ? page.tag : "all";
  const cycle = typeof page.cycle === "string" ? page.cycle : null;
  return {
    range: page.time === "upcoming" || page.time === "past" ? page.time : "all",
    date_from: "",
    date_to: "",
    // Ohne Zyklus der Seite: aktuelle Periode des Hauptzyklus vorwählen (sobald die Zyklen geladen sind)
    cycle: cycle === null ? primaryCycleSelection(configs) : cycle === "" ? "" : cycle === "all" ? CURRENT_CYCLES : `${cycle}|0`,
    tags: tag !== "all" && tag !== NO_TAG_PAGE_FILTER && tag !== HOLIDAY_PAGE_FILTER ? [tag] : [],
    untagged: tag === NO_TAG_PAGE_FILTER,
    categories: [],
    holidays: tag === HOLIDAY_PAGE_FILTER ? "only" : page.hide_holidays ? "exclude" : "include",
    include_cancelled: true,
    query: typeof page.search === "string" ? page.search.trim().slice(0, 200) : "",
    exclude_ids: [],
  };
}

export type CyclePeriod = { configId: string; year: number };

/** Gewählte Zyklusperioden; Zyklen, die es nicht (mehr) gibt, fallen weg. */
export function selectedPeriods(filter: EventExportFilter, configs: CycleConfigSummary[], today: string): CyclePeriod[] {
  if (!filter.cycle) return [];
  if (filter.cycle === CURRENT_CYCLES) {
    return configs.map((config) => ({ configId: config.id, year: getCycleYear(today, config.reset_month, config.reset_day) }));
  }
  const [configId, offsetText] = filter.cycle.split("|");
  const config = configs.find((item) => item.id === configId);
  if (!config) return [];
  return [{ configId, year: getCycleYear(today, config.reset_month, config.reset_day) + (Number(offsetText) || 0) }];
}

/** von–bis; vertauschte Eingabe gilt als derselbe Zeitraum (der Server lehnt von > bis ab). */
export function customBounds(filter: EventExportFilter): { from: string; to: string } {
  const { date_from: from, date_to: to } = filter;
  return from && to && from > to ? { from: to, to: from } : { from, to };
}

function endDate(event: EventSummary): string {
  return event.event_end_date && event.event_end_date >= event.event_date ? event.event_end_date : event.event_date;
}

function tagValues(event: EventSummary): string[] {
  const raw = (event.tag ?? "").trim();
  if (!raw) return [];
  return [raw.toLowerCase(), ...raw.split(",").map((part) => part.trim().toLowerCase()).filter(Boolean)];
}

/** Ganze Tag-Texte (wie in der Seitenleiste der Terminseite), ohne Ferien & Feiertage. */
export function eventTags(events: EventSummary[]): string[] {
  return [...new Set(events.filter((event) => !isHolidayEvent(event)).map((event) => (event.tag ?? "").trim()).filter(Boolean))].sort((a, b) =>
    a.localeCompare(b)
  );
}

/** Wie event_matches_export_filter auf dem Server, ohne exclude_ids. */
export function matchesEventFilter(
  event: EventSummary,
  filter: EventExportFilter,
  context: { today: string; periods: CyclePeriod[]; configs: CycleConfigSummary[] }
): boolean {
  const start = event.event_date;
  const end = endDate(event);
  const holiday = isHolidayEvent(event);
  if (holiday && filter.holidays === "exclude") return false;
  if (!holiday && filter.holidays === "only") return false;
  if (!filter.include_cancelled && event.is_cancelled) return false;
  if (filter.range === "upcoming" && end < context.today) return false;
  if (filter.range === "past" && end >= context.today) return false;
  if (filter.range === "custom") {
    const { from, to } = customBounds(filter);
    if (from && end < from) return false;
    if (to && start > to) return false;
  }
  if (context.periods.length > 0) {
    const inPeriod = context.periods.some(({ configId, year }) => {
      const config = context.configs.find((item) => item.id === configId);
      if (!config) return false;
      const startYear = getCycleYear(start, config.reset_month, config.reset_day);
      const endYear = getCycleYear(end, config.reset_month, config.reset_day);
      if (startYear <= year && year <= endYear) return true;
      return (event.cycle_assignments ?? []).some((assignment) => assignment.cycle_config_id === configId && assignment.cycle_year === year);
    });
    if (!inPeriod) return false;
  }
  if (!holiday) {
    if (filter.categories.length > 0 && !filter.categories.includes(EVENT_CATEGORY_CODES[event.event_category_id])) return false;
    const wanted = filter.tags.map((tag) => tag.trim().toLowerCase()).filter(Boolean);
    if (wanted.length > 0 || filter.untagged) {
      const values = tagValues(event);
      if (!((filter.untagged && values.length === 0) || (values.length > 0 && wanted.some((tag) => values.includes(tag))))) return false;
    }
  }
  const query = filter.query.trim().toLowerCase();
  if (query) {
    const haystack = [event.title, event.tag, event.description, event.location].map((value) => value ?? "").join(" ").toLowerCase();
    if (!haystack.includes(query)) return false;
  }
  return true;
}

/** Sortierung wie im Export: Datum, dann Titel. */
export function sortEvents(events: EventSummary[]): EventSummary[] {
  return [...events].sort((a, b) => a.event_date.localeCompare(b.event_date) || a.title.localeCompare(b.title));
}

/** Seitenkontext für den Export: nur `export_filter`, gesetzte Felder. */
export function eventExportParams(filter: EventExportFilter, periods: CyclePeriod[]): Record<string, unknown> {
  const custom = filter.range === "custom";
  const { from, to } = customBounds(filter);
  return {
    export_filter: {
      range: filter.range,
      ...(custom && from ? { date_from: from } : {}),
      ...(custom && to ? { date_to: to } : {}),
      ...(periods.length ? { cycles: periods.map((period) => ({ config_id: period.configId, year: period.year })) } : {}),
      ...(filter.tags.length ? { tags: filter.tags } : {}),
      ...(filter.untagged ? { untagged: true } : {}),
      ...(filter.categories.length ? { categories: filter.categories } : {}),
      holidays: filter.holidays,
      include_cancelled: filter.include_cancelled,
      ...(filter.query.trim() ? { query: filter.query.trim() } : {}),
      ...(filter.exclude_ids.length ? { exclude_ids: filter.exclude_ids } : {}),
    },
  };
}
