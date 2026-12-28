import { describe, expect, it } from "vitest";

import type { TimeEntry } from "@/lib/time/types";

import { sumsByActivity } from "./project-time-panel";
import { entryFlags, groupByPersonWeek } from "./time-approvals-view";
import { weeklySums } from "./time-reports-view";
import { monthList, parseRateInput } from "./time-settings-view";

function entry(over: Partial<TimeEntry>): TimeEntry {
  return {
    id: crypto.randomUUID(), person: { id: "p1", name: "Anna Beispiel" }, entered_by_other: false, project: { id: "pr", number: 14, title: "Umbau" },
    activity: { id: "a1", name: "Montage" }, work_date: "2027-03-16", start_time: null, end_time: null, break_minutes: null, minutes: 60,
    rounded_minutes: 60, rounding_unit: 15, billable: true, description: "Text", status: "submitted", reject_reason: null, submitted_at: null,
    decided_at: null, corrected_at: null, correction_reason: null, rate_rappen: null, lock_version: 1, ...over,
  };
}

describe("Freigaben", () => {
  it("gruppiert je Person und Woche, neuste Woche zuerst", () => {
    const groups = groupByPersonWeek([
      entry({ work_date: "2027-03-09" }), entry({ work_date: "2027-03-16", minutes: 30 }), entry({ work_date: "2027-03-17" }),
      entry({ person: { id: "p2", name: "Beat" }, work_date: "2027-03-16" }),
    ]);
    expect(groups.map((g) => [g.personName, g.week, g.minutes])).toEqual([["Anna Beispiel", 11, 90], ["Beat", 11, 60], ["Anna Beispiel", 10, 60]]);
  });

  it("markiert mehr als 10 h am Tag, Sonntag und fehlenden Text", () => {
    const long = entry({ minutes: 660, work_date: "2027-03-21", description: " " });
    const day = new Map([["p1|2027-03-21", 660]]);
    expect(entryFlags(long, day)).toEqual(["long", "sunday", "noText"]);
    expect(entryFlags(entry({}), new Map())).toEqual([]);
  });
});

describe("Projekt und Auswertung", () => {
  it("Summen je Tätigkeit aus gerundeten Minuten, ohne Zurückgewiesenes", () => {
    const sums = sumsByActivity([entry({ rounded_minutes: 45 }), entry({ rounded_minutes: 15, billable: false }), entry({ status: "rejected", rounded_minutes: 600 })]);
    expect(sums).toEqual([{ name: "Montage", minutes: 60, billable: 45, entries: 2 }]);
  });

  it("Wochen-Summen auch für leere Wochen", () => {
    expect(weeklySums([entry({ work_date: "2027-03-02", rounded_minutes: 90 })], "2027-03-01", "2027-03-14")).toEqual([
      { monday: "2027-03-01", minutes: 90 }, { monday: "2027-03-08", minutes: 0 },
    ]);
  });
});

describe("Einstellungen", () => {
  it("Satz in Franken → Rappen ohne Fliesskomma", () => {
    expect(parseRateInput("120")).toBe(12000);
    expect(parseRateInput("1'200.5")).toBe(120050);
    expect(parseRateInput("0.29")).toBe(29);
    expect(parseRateInput("")).toBe(0);
    expect(parseRateInput("12.345")).toBeNull();
    expect(parseRateInput("abc")).toBeNull();
  });

  it("Monatsliste: zwölf Monate plus ältere gesperrte, neuster zuerst", () => {
    const months = monthList([{ month: "2025-01-01", locked_at: "2025-02-01T00:00:00Z" }], "2027-03-17");
    expect(months[0]).toBe("2027-03-01");
    expect(months[11]).toBe("2026-04-01");
    expect(months.at(-1)).toBe("2025-01-01");
    expect(months).toHaveLength(13);
  });
});
