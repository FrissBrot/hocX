"use client";

// Export-Dialog, Schritt 1 für Termine: Zeitraum, Jahreszyklus, Tags, Kategorien, Ferien &
// Feiertage, abgesagte und einzelne Termine von Hand an- oder abwählen. Vorbelegt mit den Filtern
// der Terminseite; der Server wendet dieselben Regeln an (lib/documents/event-export-filter.ts).
import { useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DateInput } from "@/components/ui/date-input";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { SearchableMultiSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { browserApiFetch } from "@/lib/api/client";
import {
  CURRENT_CYCLES,
  CyclePeriod,
  EVENT_CATEGORY_CODES,
  EventCategoryCode,
  EventExportFilter,
  EventHolidayMode,
  eventTags,
  EventRangeMode,
  matchesEventFilter,
  sortEvents,
} from "@/lib/documents/event-export-filter";
import { isHolidayEvent } from "@/lib/events/categories";
import { formatCycleName, getCycleYear } from "@/lib/utils/cycle";
import { formatShortMonthDate } from "@/lib/utils/format";
import { CycleConfigSummary, EventSummary } from "@/types/api";

const PAGE_SIZE = 500;
const CYCLE_OFFSETS = [-1, 0, 1];

export type ExportEventsData = { events: EventSummary[]; configs: CycleConfigSummary[] };

/** Alle Termine (wie GET /api/events, seitenweise) und Zyklen des Mandanten. null = lädt,
 * "error" = nicht ladbar (dann blockiert der Dialog den Export nicht, der Server filtert trotzdem). */
export function useExportEvents(enabled: boolean): ExportEventsData | null | "error" {
  const [data, setData] = useState<ExportEventsData | null | "error">(null);
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    (async () => {
      const events: EventSummary[] = [];
      for (let skip = 0; ; skip += PAGE_SIZE) {
        const page = (await browserApiFetch<EventSummary[]>(`/api/events?skip=${skip}&limit=${PAGE_SIZE}`)) ?? [];
        events.push(...page);
        if (page.length < PAGE_SIZE) break;
      }
      // Ohne Zyklen (Recht fehlt, Fehler) bleibt der Zyklusfilter leer, der Rest funktioniert
      const configs = (await browserApiFetch<CycleConfigSummary[]>("/api/cycle-configs").catch(() => [])) ?? [];
      return { events, configs };
    })()
      .then((loaded) => active && setData(loaded))
      .catch(() => active && setData("error"));
    return () => {
      active = false;
    };
  }, [enabled]);
  return data;
}

type Option = { id: string; label: string };

type Props = {
  data: ExportEventsData | null | "error";
  today: string;
  periods: CyclePeriod[];
  value: EventExportFilter;
  onChange: (next: EventExportFilter) => void;
};

export function EventExportFilters({ data, today, periods, value, onChange }: Props) {
  const t = useTranslations("documentStudio.export.eventFilter");
  const locale = useLocale();
  const loaded = data !== null && data !== "error";
  const all = useMemo(() => (loaded ? data.events : []), [loaded, data]);
  const configs = useMemo(() => (loaded ? data.configs : []), [loaded, data]);
  const set = (patch: Partial<EventExportFilter>) => onChange({ ...value, ...patch });
  const context = { today, periods, configs };
  // Zähler einer Option: alle übrigen Filter wie gewählt, dieser mit dem Wert der Option
  const count = (patch: Partial<EventExportFilter>) => all.filter((event) => matchesEventFilter(event, { ...value, ...patch }, context)).length;

  const candidates = useMemo(
    () => sortEvents(all.filter((event) => matchesEventFilter(event, value, { today, periods, configs }))),
    [all, value, today, periods, configs]
  );
  const excluded = new Set(value.exclude_ids);
  const selectedCount = candidates.filter((event) => !excluded.has(event.id)).length;

  const tagOptions = useMemo<Option[]>(
    () => [{ id: "", label: t("untagged") }, ...eventTags(all).map((tag) => ({ id: tag, label: tag }))],
    [all, t]
  );
  // Kategorien nur, wenn die Termine mehr als eine haben (sonst ist die Auswahl leer)
  const categoryOptions = useMemo<Option[]>(() => {
    const codes = new Set(all.filter((event) => !isHolidayEvent(event)).map((event) => EVENT_CATEGORY_CODES[event.event_category_id]).filter(Boolean));
    return [...codes].map((code) => ({ id: code, label: t(`category.${code}`) }));
  }, [all, t]);
  const hasHolidays = all.some((event) => isHolidayEvent(event)) || value.holidays === "only";

  const shortDate = (iso: string) => formatShortMonthDate(iso, locale);
  const rangeOptions: { value: EventRangeMode; label: string; count?: number }[] = [
    { value: "all", label: t("range.all"), count: count({ range: "all" }) },
    { value: "upcoming", label: t("range.upcoming"), count: count({ range: "upcoming" }) },
    { value: "past", label: t("range.past"), count: count({ range: "past" }) },
    { value: "custom", label: t("range.custom") },
  ];
  const holidayOptions: { value: EventHolidayMode; label: string }[] = [
    { value: "exclude", label: t("holidays.exclude") },
    { value: "include", label: t("holidays.include") },
    { value: "only", label: t("holidays.only") },
  ];

  function setExcluded(ids: string[]) {
    set({ exclude_ids: ids });
  }

  function dateLabel(event: EventSummary) {
    const end = event.event_end_date && event.event_end_date > event.event_date ? event.event_end_date : null;
    return end ? t("item.dateRange", { start: shortDate(event.event_date), end: shortDate(end) }) : shortDate(event.event_date);
  }

  return (
    <section className="export-step" aria-labelledby="export-step-events">
      <div className="export-step-head">
        <span className="export-step-number" aria-hidden="true">
          1
        </span>
        <h3 id="export-step-events" className="export-step-title">
          {t("title")}
        </h3>
        <span className="export-step-meta num" aria-live="polite" data-testid="event-export-count">
          {data === null ? t("loading") : t("selection", { selected: selectedCount, total: candidates.length })}
        </span>
      </div>

      <div className="export-filter" role="group" aria-labelledby="export-filter-range">
        <span className="field-label" id="export-filter-range">{t("rangeLabel")}</span>
        <FilterTabs variant="chips" options={rangeOptions} value={value.range} onChange={(range) => set({ range })} />
        {value.range === "custom" && (
          <div className="two-col">
            <label className="field-stack">
              <span className="field-label">{t("from")}</span>
              <DateInput value={value.date_from} max={value.date_to || undefined} onChange={(next) => set({ date_from: next })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("to")}</span>
              <DateInput value={value.date_to} min={value.date_from || undefined} onChange={(next) => set({ date_to: next })} />
            </label>
          </div>
        )}
      </div>

      <div className="two-col">
        {configs.length > 0 && (
          <label className="field-stack">
            <span className="field-label">{t("cycle")}</span>
            <Select value={value.cycle} onChange={(event) => set({ cycle: event.target.value })}>
              <option value="">{t("cycleAll")}</option>
              {configs.length > 1 && <option value={CURRENT_CYCLES}>{t("cycleCurrentAll")}</option>}
              {configs.map((config) => {
                const current = getCycleYear(today, config.reset_month, config.reset_day);
                return (
                  <optgroup key={config.id} label={config.name}>
                    {CYCLE_OFFSETS.map((offset) => (
                      <option key={offset} value={`${config.id}|${offset}`}>
                        {offset === 0
                          ? t("cycleCurrent", { name: formatCycleName(config.name_pattern, current) })
                          : formatCycleName(config.name_pattern, current + offset)}
                      </option>
                    ))}
                  </optgroup>
                );
              })}
            </Select>
          </label>
        )}
        <label className="field-stack">
          <span className="field-label">{t("tags")}</span>
          <SearchableMultiSelect
            options={tagOptions}
            getId={(option) => option.id}
            getLabel={(option) => option.label}
            values={[...(value.untagged ? [""] : []), ...value.tags]}
            onChange={(ids) => set({ untagged: ids.includes(""), tags: ids.filter((id) => id !== "") })}
            emptySelectionLabel={t("allTags")}
            placeholder={t("allTags")}
          />
        </label>
        {categoryOptions.length > 1 && (
          <label className="field-stack">
            <span className="field-label">{t("categories")}</span>
            <SearchableMultiSelect
              options={categoryOptions}
              getId={(option) => option.id}
              getLabel={(option) => option.label}
              values={value.categories}
              onChange={(ids) => set({ categories: ids as EventCategoryCode[] })}
              emptySelectionLabel={t("allCategories")}
              placeholder={t("allCategories")}
            />
          </label>
        )}
      </div>

      {hasHolidays && (
        <div className="export-filter" role="group" aria-labelledby="export-filter-holidays">
          <span className="field-label" id="export-filter-holidays">{t("holidaysLabel")}</span>
          <FilterTabs variant="chips" options={holidayOptions} value={value.holidays} onChange={(holidays) => set({ holidays })} />
        </div>
      )}

      <label className="studio-inline-check">
        <input type="checkbox" checked={value.include_cancelled} onChange={(event) => set({ include_cancelled: event.target.checked })} />
        <span>{t("includeCancelled")}</span>
      </label>

      {value.query && (
        <p className="muted export-event-query">
          {t("query", { query: value.query })}{" "}
          <button type="button" className="button-secondary button-ghost" onClick={() => set({ query: "" })}>
            {t("clearQuery")}
          </button>
        </p>
      )}

      <div className="export-todo-list">
        <div className="export-todo-list-head">
          <span className="field-label">{t("pick")}</span>
          <button type="button" className="button-secondary button-ghost" onClick={() => setExcluded(value.exclude_ids.filter((id) => !candidates.some((event) => event.id === id)))}>
            {t("all")}
          </button>
          <button type="button" className="button-secondary button-ghost" onClick={() => setExcluded([...new Set([...value.exclude_ids, ...candidates.map((event) => event.id)])])}>
            {t("none")}
          </button>
        </div>
        {data === null ? (
          <p className="muted">{t("loading")}</p>
        ) : data === "error" ? (
          <p className="muted export-todo-empty">{t("loadFailed")}</p>
        ) : candidates.length === 0 ? (
          <p className="muted export-todo-empty">{t("empty")}</p>
        ) : (
          candidates.map((event) => {
            const checked = !excluded.has(event.id);
            return (
              <label key={event.id} className={checked ? "export-todo-item" : "export-todo-item export-todo-item-off"}>
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={(change) =>
                    setExcluded(change.target.checked ? value.exclude_ids.filter((id) => id !== event.id) : [...value.exclude_ids, event.id])
                  }
                />
                <span className="export-todo-text">
                  <span className={event.is_cancelled ? "export-todo-task export-event-cancelled" : "export-todo-task"}>{event.title}</span>
                  <span className="export-todo-meta">
                    {dateLabel(event)}
                    {event.is_cancelled ? ` · ${t("item.cancelled")}` : ""}
                  </span>
                </span>
                {(event.tag ?? "").trim() && <span className="export-todo-tag">{(event.tag ?? "").trim()}</span>}
              </label>
            );
          })
        )}
      </div>
    </section>
  );
}
