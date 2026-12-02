import { describe, expect, it } from "vitest";

import type { CycleConfigSummary, EventSummary } from "@/types/api";

import {
  CURRENT_CYCLES,
  eventExportParams,
  initialEventExportFilter,
  matchesEventFilter,
  pageSetsCycle,
  primaryCycleSelection,
  selectedPeriods,
  type EventExportFilter,
} from "./event-export-filter";

// Gleiche Fälle wie backend/tests/documents/test_event_export_filter.py
const TODAY = "2026-06-15";
const base = initialEventExportFilter();

function event(title: string, start: string, overrides: Partial<EventSummary> = {}): EventSummary {
  return { id: title, title, event_date: start, event_end_date: null, tag: null, event_category_id: 4, is_cancelled: false, description: null, location: null, cycle_assignments: [], ...overrides } as EventSummary;
}

const context = { today: TODAY, periods: [], configs: [] };
const matches = (item: EventSummary, patch: Partial<EventExportFilter>) => matchesEventFilter(item, { ...base, holidays: "exclude", ...patch }, context);

describe("matchesEventFilter", () => {
  it("filters by period like the server", () => {
    const running = event("läuft", "2026-06-10", { event_end_date: "2026-06-20" });
    const past = event("vorbei", "2026-06-01");
    const today = event("heute", TODAY);
    expect(matches(running, { range: "upcoming" })).toBe(true);
    expect(matches(today, { range: "upcoming" })).toBe(true);
    expect(matches(past, { range: "upcoming" })).toBe(false);
    expect(matches(past, { range: "past" })).toBe(true);
    expect(matches(today, { range: "past" })).toBe(false);
    expect(matches(running, { range: "custom", date_from: "2026-06-18", date_to: "2026-06-30" })).toBe(true);
    // vertauscht gilt als derselbe Zeitraum
    expect(matches(running, { range: "custom", date_from: "2026-06-30", date_to: "2026-06-18" })).toBe(true);
    expect(matches(past, { range: "custom", date_from: "2026-06-02" })).toBe(false);
  });

  it("filters by tags, categories, holidays, cancelled and search", () => {
    const multi = event("Lager", TODAY, { tag: "Lager, Sommer" });
    const plain = event("ohne", TODAY);
    const holiday = event("Ferien", TODAY, { event_category_id: 5 });
    const cancelled = event("abgesagt", TODAY, { tag: "Sitzung", is_cancelled: true });
    expect(matches(multi, { tags: ["sommer"] })).toBe(true);
    expect(matches(multi, { tags: ["Lager, Sommer"] })).toBe(true);
    expect(matches(plain, { tags: ["Sommer"] })).toBe(false);
    expect(matches(plain, { untagged: true })).toBe(true);
    expect(matches(multi, { untagged: true })).toBe(false);
    expect(matches(plain, { categories: ["other"] })).toBe(true);
    expect(matches(plain, { categories: ["camp"] })).toBe(false);
    expect(matches(holiday, {})).toBe(false);
    expect(matches(holiday, { holidays: "include", tags: ["Lager"], categories: ["camp"] })).toBe(true);
    expect(matches(plain, { holidays: "only" })).toBe(false);
    expect(matches(cancelled, { include_cancelled: false })).toBe(false);
    expect(matches(multi, { query: "LAG" })).toBe(true);
    expect(matches(multi, { query: "xyz" })).toBe(false);
  });

  it("matches a cycle period by date or explicit assignment", () => {
    const configs = [{ id: "c1", name: "Vereinsjahr", reset_month: 7, reset_day: 31 }] as CycleConfigSummary[];
    const filter = { ...base, cycle: "c1|0" };
    const periods = selectedPeriods(filter, configs, TODAY);
    expect(periods).toEqual([{ configId: "c1", year: 2025 }]);
    const ctx = { today: TODAY, periods, configs };
    expect(matchesEventFilter(event("in", "2025-09-01"), filter, ctx)).toBe(true);
    expect(matchesEventFilter(event("aus", "2026-09-01"), filter, ctx)).toBe(false);
    const assigned = event("zugeordnet", "2026-09-01", { cycle_assignments: [{ cycle_config_id: "c1", cycle_year: 2025 }] as EventSummary["cycle_assignments"] });
    expect(matchesEventFilter(assigned, filter, ctx)).toBe(true);
    expect(selectedPeriods({ ...base, cycle: CURRENT_CYCLES }, configs, TODAY)).toEqual([{ configId: "c1", year: 2025 }]);
    expect(selectedPeriods({ ...base, cycle: "weg|0" }, configs, TODAY)).toEqual([]);
  });
});

describe("initialEventExportFilter", () => {
  it("takes over the filters of the events page", () => {
    expect(initialEventExportFilter({ time: "upcoming", tag: "Lager", hide_holidays: true, cycle: "all", search: " grill " })).toMatchObject({
      range: "upcoming",
      tags: ["Lager"],
      untagged: false,
      holidays: "exclude",
      cycle: CURRENT_CYCLES,
      query: "grill",
    });
    expect(initialEventExportFilter({ tag: "__no_tag__", cycle: "c1" })).toMatchObject({ untagged: true, tags: [], holidays: "include", cycle: "c1|0" });
    expect(initialEventExportFilter({ tag: "__holidays__" })).toMatchObject({ holidays: "only", tags: [] });
  });

  it("sends only the set fields as export_filter", () => {
    const params = eventExportParams({ ...base, range: "custom", date_from: "2026-07-01", date_to: "", tags: ["Lager"], exclude_ids: ["e1"] }, [{ configId: "c1", year: 2025 }]);
    expect(params).toEqual({
      export_filter: {
        range: "custom",
        date_from: "2026-07-01",
        cycles: [{ config_id: "c1", year: 2025 }],
        tags: ["Lager"],
        holidays: "include",
        include_cancelled: true,
        exclude_ids: ["e1"],
      },
    });
  });

  it("wählt ohne Zyklus der Seite die aktuelle Periode des Hauptzyklus (Einrichtung 1.11)", () => {
    const configs = [{ id: "a", is_primary: false }, { id: "b", is_primary: true }];
    expect(initialEventExportFilter({}, configs).cycle).toBe("b|0");
    expect(initialEventExportFilter({}, []).cycle).toBe("");
    // Die Seite hat «alle Perioden» bzw. einen Zyklus gesetzt: das gilt
    expect(initialEventExportFilter({ cycle: "" }, configs).cycle).toBe("");
    expect(initialEventExportFilter({ cycle: "a" }, configs).cycle).toBe("a|0");
    expect(pageSetsCycle({})).toBe(false);
    expect(pageSetsCycle({ cycle: "" })).toBe(true);
    expect(primaryCycleSelection([{ id: "x", is_primary: false }])).toBe("x|0");
  });
});
