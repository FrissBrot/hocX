import { describe, expect, it } from "vitest";
import {
  formatCaptureDateTime,
  formatLongDateRange,
  formatDate,
  formatFileSize,
  formatDateInputValue,
  formatDateRange,
  formatDateTime,
  formatShortMonthYear,
  formatWeekdayDayMonth,
  parseDateInputValue,
} from "./format";

describe("formatDate", () => {
  it("formats an ISO date string as dd.mm.yyyy", () => {
    expect(formatDate("2026-03-01")).toBe("01.03.2026");
  });

  it("formats an ISO datetime string using only the date part", () => {
    expect(formatDate("2026-03-01T12:34:56Z")).toBe("01.03.2026");
  });

  it("returns an empty string for null/undefined/empty input", () => {
    expect(formatDate(null)).toBe("");
    expect(formatDate(undefined)).toBe("");
    expect(formatDate("")).toBe("");
  });

  it("falls back to the raw input for a string that is not a valid date at all", () => {
    expect(formatDate("not a date")).toBe("not a date");
  });
});

describe("formatDateRange", () => {
  it("returns a single formatted date when start and end are the same day", () => {
    expect(formatDateRange("2026-03-01", "2026-03-01")).toBe("01.03.2026");
  });

  it("joins distinct start/end dates with a dash", () => {
    expect(formatDateRange("2026-03-01", "2026-03-05")).toBe("01.03.2026 - 05.03.2026");
  });

  it("returns just the start date when there is no end date", () => {
    expect(formatDateRange("2026-03-01", null)).toBe("01.03.2026");
    expect(formatDateRange("2026-03-01")).toBe("01.03.2026");
  });

  it("returns an empty string when there is no start date", () => {
    expect(formatDateRange(null, "2026-03-05")).toBe("");
  });
});

describe("parseDateInputValue", () => {
  it("accepts a valid ISO date", () => {
    expect(parseDateInputValue("2026-03-01")).toBe("2026-03-01");
  });

  it("normalizes a dd.mm.yyyy display date to ISO", () => {
    expect(parseDateInputValue("1.3.2026")).toBe("2026-03-01");
    expect(parseDateInputValue("01.03.2026")).toBe("2026-03-01");
  });

  it("returns an empty string for empty/blank input", () => {
    expect(parseDateInputValue("")).toBe("");
    expect(parseDateInputValue("   ")).toBe("");
    expect(parseDateInputValue(null)).toBe("");
  });

  it("returns null for a syntactically-plausible but calendar-invalid date", () => {
    expect(parseDateInputValue("2026-02-30")).toBeNull();
    expect(parseDateInputValue("31.04.2026")).toBeNull();
  });

  it("returns null for garbage input", () => {
    expect(parseDateInputValue("hello world")).toBeNull();
  });
});

describe("formatDateInputValue", () => {
  it("round-trips a display-format date through parsing and formatting", () => {
    expect(formatDateInputValue("2026-03-01")).toBe("01.03.2026");
  });

  it("returns an empty string for an unparseable date", () => {
    expect(formatDateInputValue("not-a-date")).toBe("");
  });
});

describe("formatDateTime", () => {
  it("formats an ISO datetime with date and 24h time", () => {
    // Europe/Zurich is UTC+1 in March (before DST switch in late March).
    expect(formatDateTime("2026-03-01T09:30:00Z")).toBe("01.03.2026, 10:30");
  });

  it("returns an empty string for null/undefined input", () => {
    expect(formatDateTime(null)).toBe("");
    expect(formatDateTime(undefined)).toBe("");
  });

  it("falls back to formatDate for an unparseable datetime", () => {
    expect(formatDateTime("not a date")).toBe(formatDate("not a date"));
  });
});

describe("formatFileSize mit UI-Sprache", () => {
  it("bleibt ohne Locale beim Punkt und nutzt mit Locale das Dezimalzeichen der Sprache", () => {
    expect(formatFileSize(1.5 * 1024 * 1024)).toBe("1.5 MB");
    expect(formatFileSize(1.5 * 1024 * 1024, "de")).toBe("1.5 MB"); // de-CH: Punkt
    expect(formatFileSize(1.5 * 1024 * 1024, "fr")).toBe("1,5 MB");
    expect(formatFileSize(1.5 * 1024 * 1024, "en")).toBe("1.5 MB");
    expect(formatFileSize(512)).toBe("512 B");
  });
});

describe("formatLongDateRange (Aufnahmedaten der Teilen-Seite)", () => {
  // Aufnahmezeiten sind "schwebende" Kamerazeit, als UTC gespeichert (wie formatCaptureDateTime):
  // ein Foto vom 12.07. um 23:30 Kamerazeit darf nicht als 13.07. erscheinen (Nachtlauf 2026-11-20).
  it("verschiebt eine späte Aufnahme nicht auf den nächsten Tag", () => {
    expect(formatLongDateRange("2024-07-12T23:30:00Z", "2024-07-12T23:45:00Z", "de")).toBe("12. Juli 2024");
    expect(formatLongDateRange("2024-07-10T09:00:00Z", "2024-07-12T23:30:00Z", "de")).toBe("10.–12. Juli 2024");
    expect(formatLongDateRange("2024-12-31T23:30:00Z", null, "de")).toBe("31. Dezember 2024");
    // ohne Zonenangabe (naive Spalte) ebenfalls als UTC, unabhängig von der Zeitzone des Rechners
    expect(formatLongDateRange("2024-07-12T23:30:00", null, "de")).toBe("12. Juli 2024");
  });
});

describe("formatCaptureDateTime (Kamerazeit)", () => {
  it("zeigt die Kamerazeit unverschoben, mit und ohne Zonenangabe", () => {
    expect(formatCaptureDateTime("2026-07-12T16:27:00", null, "de")).toBe("12.07.2026, 16:27");
    expect(formatCaptureDateTime("2026-07-12T16:27:00Z", null, "de")).toBe("12.07.2026, 16:27");
    expect(formatCaptureDateTime("2026-07-12T16:27:00+00:00", "+02:00", "de")).toBe("12.07.2026, 16:27 (+02:00)");
    expect(formatCaptureDateTime("2026-12-31T23:30:00.5", null, "de")).toBe("31.12.2026, 23:30");
  });
});

describe("Foto-Zeitleiste: Monat/Jahr und Wochentag in der UI-Sprache", () => {
  it("formatiert ohne Zeitzonenverschiebung", () => {
    expect(formatShortMonthYear("2026-10-01", "de")).toMatch(/^Okt\.? 2026$/);
    expect(formatShortMonthYear("2026-10-31", "en")).toMatch(/^Oct 2026$/);
    expect(formatShortMonthYear("kaputt", "de")).toBe("");
    expect(formatWeekdayDayMonth("2026-10-09", "de")).toContain("9. Okt");
    expect(formatWeekdayDayMonth("2026-10-09", "fr")).toMatch(/ven/);
    expect(formatWeekdayDayMonth("", "de")).toBe("");
  });
});
