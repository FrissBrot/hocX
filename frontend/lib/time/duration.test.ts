import { describe, expect, it } from "vitest";

import { addDays, formatClock, formatHours, formatHoursShort, isoWeek, isSunday, mondayOf, monthStart, parseDuration, spanMinutes, weekDays } from "./duration";

describe("parseDuration", () => {
  it.each([
    ["1.5", 90], ["1,5", 90], ["1.5h", 90], ["1:30", 90], ["0:15", 15], [":45", 45], ["90m", 90], ["90 min", 90],
    ["2h 15m", 135], ["2", 120], ["0.25", 15], ["24", 1440],
  ])("%s → %i Minuten", (input, minutes) => {
    expect(parseDuration(input)).toBe(minutes);
  });

  it.each(["", "abc", "0", "0:00", "1:75", "25", "-1", "1.2.3", "1:2:3"])("%s ist ungültig", (input) => {
    expect(parseDuration(input)).toBeNull();
  });
});

describe("Anzeige", () => {
  it("Stunden mit zwei Stellen und Uhr-Schreibweise", () => {
    expect(formatHours(90)).toBe("1.50");
    expect(formatHours(15)).toBe("0.25");
    expect(formatHoursShort(150)).toBe("2.5");
    expect(formatHoursShort(240)).toBe("4");
    expect(formatHoursShort(165)).toBe("2.75");
    expect(formatHoursShort(0)).toBe("0");
    expect(formatHours(20)).toBe("0.33");
    expect(formatHours(0)).toBe("0.00");
    expect(formatClock(135)).toBe("2:15");
  });

  it("Spanne von/bis mit Pause", () => {
    expect(spanMinutes("08:00", "12:00", 30)).toBe(210);
    expect(spanMinutes("12:00", "08:00", 0)).toBeNull();
    expect(spanMinutes("", "08:00", 0)).toBeNull();
  });
});

describe("Kalender", () => {
  it("Woche ab Montag und ISO-Kalenderwoche", () => {
    expect(mondayOf("2027-03-17")).toBe("2027-03-15");
    expect(mondayOf("2027-03-21")).toBe("2027-03-15");
    expect(mondayOf("2027-03-15")).toBe("2027-03-15");
    expect(weekDays("2027-03-15")).toEqual(["2027-03-15", "2027-03-16", "2027-03-17", "2027-03-18", "2027-03-19", "2027-03-20", "2027-03-21"]);
    expect(isoWeek("2027-03-17")).toBe(11);
    expect(isoWeek("2026-12-31")).toBe(53);
    expect(isoWeek("2027-01-04")).toBe(1);
    expect(addDays("2027-02-28", 1)).toBe("2027-03-01");
    expect(monthStart("2027-03-17")).toBe("2027-03-01");
    expect(isSunday("2027-03-21")).toBe(true);
  });
});
