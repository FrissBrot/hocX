import { describe, expect, it } from "vitest";

import { formatMarkerRange, lastAllDayDate, shiftIsoDay } from "./time-markers";

describe("Aktivitäten: Zeitangaben als Wanduhrzeit", () => {
  it("zeigt Zeiten unverändert, ohne Umrechnung in die Browser-Zone", () => {
    expect(formatMarkerRange({ starts_at: "2026-07-12T14:00", ends_at: "2026-07-12T16:30", all_day: false })).toBe("12.07.2026, 14:00–16:30");
  });

  it("nennt über Mitternacht beide Daten", () => {
    expect(formatMarkerRange({ starts_at: "2026-07-12T22:00", ends_at: "2026-07-13T01:00", all_day: false })).toBe("12.07.2026, 22:00 – 13.07.2026, 01:00");
  });

  it("zeigt ganztägige Marker mit ihrem letzten Tag (Ende ist exklusiv)", () => {
    expect(formatMarkerRange({ starts_at: "2026-07-11T00:00", ends_at: "2026-07-19T00:00", all_day: true })).toBe("11.07.2026 – 18.07.2026");
    expect(formatMarkerRange({ starts_at: "2026-07-11T00:00", ends_at: "2026-07-12T00:00", all_day: true })).toBe("11.07.2026");
    expect(lastAllDayDate({ starts_at: "2026-07-11T00:00", ends_at: "2026-07-12T00:00" })).toBe("2026-07-11");
  });

  it("rechnet Tage über Monats- und Jahresgrenzen", () => {
    expect(shiftIsoDay("2026-12-31", 1)).toBe("2027-01-01");
    expect(shiftIsoDay("2026-03-01", -1)).toBe("2026-02-28");
  });
});
