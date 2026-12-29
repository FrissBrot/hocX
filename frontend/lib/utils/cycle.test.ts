import { describe, expect, it } from "vitest";
import { eventMatchesCycleFilter, getCycleYear, isEventInOrAfterCycleYear } from "./cycle";

const vereinsjahr = { id: "vj", reset_month: 7, reset_day: 31 };

describe("eventMatchesCycleFilter", () => {
  it("filtert ohne Zyklus nicht", () => {
    expect(eventMatchesCycleFilter([], null, "2026-10-12", 0)).toBe(true);
  });

  it("trifft den Zyklus des Referenzdatums", () => {
    const assignments = [{ cycle_config_id: "vj", cycle_year: 2026 }];
    expect(eventMatchesCycleFilter(assignments, vereinsjahr, "2026-10-12", 0)).toBe(true);
    expect(eventMatchesCycleFilter(assignments, vereinsjahr, "2026-07-31", 0)).toBe(false);
  });

  it("verschiebt um den Offset", () => {
    const assignments = [{ cycle_config_id: "vj", cycle_year: 2025 }];
    expect(eventMatchesCycleFilter(assignments, vereinsjahr, "2026-10-12", -1)).toBe(true);
    expect(eventMatchesCycleFilter(assignments, vereinsjahr, "2026-10-12", 0)).toBe(false);
  });

  it("ignoriert Zuordnungen anderer Zyklen", () => {
    const assignments = [{ cycle_config_id: "semester", cycle_year: 2026 }];
    expect(eventMatchesCycleFilter(assignments, vereinsjahr, "2026-10-12", 0)).toBe(false);
  });
});

// Muss mit backend/app/core/cycle_utils.py::get_cycle_year übereinstimmen: ein Stichtag, den es
// im Monat nicht gibt (29.02. ausserhalb von Schaltjahren, 31.04., 30.02.), wird auf den letzten
// Tag des Monats gekappt - nicht in den Folgemonat übertragen.
describe("getCycleYear mit nicht existierendem Stichtag", () => {
  it("kappt 29.02. in Nicht-Schaltjahren auf den 28.02.", () => {
    expect(getCycleYear("2025-02-28", 2, 29)).toBe(2024);
    expect(getCycleYear("2025-03-01", 2, 29)).toBe(2025);
    expect(getCycleYear("2024-02-29", 2, 29)).toBe(2023);
    expect(getCycleYear("2024-03-01", 2, 29)).toBe(2024);
  });

  it("kappt 31.04. auf den 30.04.", () => {
    expect(getCycleYear("2026-04-30", 4, 31)).toBe(2025);
    expect(getCycleYear("2026-05-01", 4, 31)).toBe(2026);
  });

  it("kappt 30.02. auf den letzten Februartag", () => {
    expect(getCycleYear("2026-03-01", 2, 30)).toBe(2026);
    expect(getCycleYear("2026-03-02", 2, 30)).toBe(2026);
  });

  it("Zyklusfilter trifft die Zuordnung, die das Backend für den Termin anlegt", () => {
    const config = { id: "fj", reset_month: 2, reset_day: 29 };
    expect(eventMatchesCycleFilter([{ cycle_config_id: "fj", cycle_year: 2025 }], config, "2025-03-01", 0)).toBe(true);
  });
});

// Stichtag 31.12. (Kalenderjahr-Zyklus): der Zyklus beginnt am 01.01., Zyklusjahr = Jahr des Datums
// (backend get_cycle_year: Start = Tag nach dem vorigen Stichtag).
describe("getCycleYear mit Stichtag 31.12.", () => {
  it("liefert das Jahr des Datums", () => {
    expect(getCycleYear("2026-01-01", 12, 31)).toBe(2026);
    expect(getCycleYear("2026-06-15", 12, 31)).toBe(2026);
    expect(getCycleYear("2026-12-31", 12, 31)).toBe(2026);
  });
});

describe("isEventInOrAfterCycleYear", () => {
  const cfg = { id: "vj", reset_month: 7, reset_day: 31 };
  it("zeigt aktuelle und spätere Zyklen, nicht frühere", () => {
    expect(isEventInOrAfterCycleYear("2026-10-01", "2026-10-01", [], cfg, 2026)).toBe(true);
    expect(isEventInOrAfterCycleYear("2027-10-01", "2027-10-01", [], cfg, 2026)).toBe(true);
    expect(isEventInOrAfterCycleYear("2025-10-01", "2025-10-01", [], cfg, 2026)).toBe(false);
  });
  it("mehrtägig in die aktuelle Periode hinein und Zuordnung zu späterem Jahr", () => {
    expect(isEventInOrAfterCycleYear("2026-07-30", "2026-08-02", [], cfg, 2026)).toBe(true);
    expect(isEventInOrAfterCycleYear("2025-10-01", "2025-10-01", [{ cycle_config_id: "vj", cycle_year: 2027 }], cfg, 2026)).toBe(true);
    expect(isEventInOrAfterCycleYear("2025-10-01", "2025-10-01", [{ cycle_config_id: "x", cycle_year: 2027 }], cfg, 2026)).toBe(false);
  });
});
