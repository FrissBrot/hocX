import { describe, expect, it } from "vitest";

import type { BackupJob } from "@/types/api";

import { buildTimeline, isoDay, levelDue, retentionEstimate, runHoursOfDay, savingsPercent, scheduleSlotsForDay, zurichDay, zurichWallClockToInstant } from "./backup-utils";

function job(overrides: Partial<BackupJob>): BackupJob {
  return {
    id: "j", kind: "backup", trigger: "schedule", state: "completed", requested_by_email: null, created_at: "2026-11-24T12:16:00Z", started_at: null,
    finished_at: null, heartbeat_at: null, worker_active: false, attempt: 0, cancel_requested: false, progress: {}, error_code: null, error_message: null,
    warning_count: 0, duration_seconds: 17, backup_set: null, ...overrides,
  };
}

describe("Zeitplan in Schweizer Lokalzeit (1.7, Migration 0291)", () => {
  it("zeigt im Winter und im Sommer dieselben Uhrzeiten 01:15, 07:15, 13:15, 19:15", () => {
    expect(runHoursOfDay("2026-11-24", 6, 75)).toEqual([1.25, 7.25, 13.25, 19.25]);
    expect(runHoursOfDay("2026-07-01", 6, 75)).toEqual([1.25, 7.25, 13.25, 19.25]);
  });

  it("rechnet die echten Zeitpunkte je nach Sommer- oder Winterzeit", () => {
    expect(new Date(scheduleSlotsForDay("2026-11-24", 6, 75)[0]).toISOString()).toBe("2026-11-24T00:15:00.000Z");
    expect(new Date(scheduleSlotsForDay("2026-07-01", 6, 75)[0]).toISOString()).toBe("2026-06-30T23:15:00.000Z");
    const slots = scheduleSlotsForDay("2026-11-24", 6, 75);
    expect(slots).toHaveLength(4);
    expect(slots.every((at) => zurichDay(at) === "2026-11-24")).toBe(true);
  });

  it("Zeitumstellung wie im Worker: fehlende Stunde eine Stunde später, doppelte Stunde einmal", () => {
    // 29.03.2026 02:15 gibt es nicht -> 03:15 Sommerzeit = 01:15 UTC
    expect(scheduleSlotsForDay("2026-03-29", 24, 135).map((at) => new Date(at).toISOString())).toEqual(["2026-03-29T01:15:00.000Z"]);
    // 25.10.2026 02:15 gibt es zweimal -> erster Durchgang (Sommerzeit) = 00:15 UTC
    expect(scheduleSlotsForDay("2026-10-25", 24, 135).map((at) => new Date(at).toISOString())).toEqual(["2026-10-25T00:15:00.000Z"]);
    expect(zurichWallClockToInstant(Date.UTC(2026, 0, 15, 1, 15))).toBe(Date.parse("2026-01-15T00:15:00Z"));
  });
});

describe("7-Tage-Raster", () => {
  const settings = { interval_hours: 6, schedule_offset_minutes: 75, schedule_enabled: true };
  const now = Date.parse("2026-11-24T16:00:00Z");

  it("zeigt Ergebnis, verpasste und geplante Läufe", () => {
    const days = buildTimeline([
      job({ id: "a", created_at: "2026-11-24T00:15:30Z", state: "completed" }),
      job({ id: "b", created_at: "2026-11-24T06:16:00Z", state: "partial" }),
      job({ id: "v", kind: "verify", trigger: "manual", created_at: "2026-11-24T10:00:00Z" }),
    ], settings, now);
    expect(days).toHaveLength(7);
    const today = days[6];
    expect(today.day).toBe("2026-11-24");
    expect(today.slots.map((slot) => slot.state)).toEqual(["ok", "partial", "missed", "planned"]);
    expect(today.worst).toBe("missed");
    expect(today.marks).toEqual([expect.objectContaining({ kind: "verify" })]);
  });

  it("fasst bei mehr als 8 Läufen pro Tag zusammen (Frage 5 a)", () => {
    const days = buildTimeline([], { ...settings, interval_hours: 1 }, now);
    expect(days[0].summary).toBe(true);
    expect(buildTimeline([], { ...settings, interval_hours: 3 }, now)[0].summary).toBe(false);
  });

  it("zeigt nach der Zeitumstellung sieben aufeinanderfolgende Tage (kein Tag doppelt oder fehlend)", () => {
    // 30.03.2026 00:30 Sommerzeit (der 29.03. hat nur 23 Stunden): «jetzt minus 24 h» würde den 29.03. überspringen.
    const spring = buildTimeline([], settings, Date.parse("2026-03-29T22:30:00Z")).map((day) => day.day);
    expect(spring).toEqual(["2026-03-24", "2026-03-25", "2026-03-26", "2026-03-27", "2026-03-28", "2026-03-29", "2026-03-30"]);
    // 25.10.2026 23:30 Winterzeit (der 25.10. hat 25 Stunden): «jetzt minus 24 h» würde den 25.10. doppelt zeigen.
    const autumn = buildTimeline([], settings, Date.parse("2026-10-25T22:30:00Z")).map((day) => day.day);
    expect(autumn).toEqual(["2026-10-19", "2026-10-20", "2026-10-21", "2026-10-22", "2026-10-23", "2026-10-24", "2026-10-25"]);
  });

  it("hat ohne Zeitplan keine Slots", () => {
    expect(buildTimeline([], { ...settings, schedule_enabled: false }, now).every((day) => day.slots.length === 0)).toBe(true);
  });
});

describe("Nachweise und Speicher", () => {
  it("rechnet den verstrichenen Anteil des Intervalls", () => {
    const now = Date.parse("2026-11-24T12:00:00Z");
    expect(levelDue("2026-11-24T09:00:00Z", 6 * 3_600_000, now)).toMatchObject({ pct: 50, overdue: false });
    expect(levelDue("2026-11-23T00:00:00Z", 6 * 3_600_000, now)).toMatchObject({ pct: 100, overdue: true });
    expect(levelDue(null, 1000, now)).toMatchObject({ overdue: true, dueAt: null });
  });

  it("zeigt die echte Ersparnis über alle Punkte statt einer Fantasiezahl", () => {
    expect(savingsPercent(300 * 1024 ** 3, 7.6 * 1024 ** 3)).toBe(97);
    expect(savingsPercent(null, 10)).toBeNull();
  });

  it("schätzt Rückblick und Punkte der Aufbewahrung", () => {
    const estimate = retentionEstimate({ interval_hours: 6, keep_within_days: 14, keep_daily: 14, keep_weekly: 8, keep_monthly: 12 });
    expect(estimate.lookbackDays).toBe(360);
    expect(estimate.points).toBeGreaterThan(56);
    expect(estimate.segments.map((segment) => segment.key)).toEqual(["within", "weekly", "monthly"]);
  });
});

describe("isoDay", () => {
  it("liefert das lokale Kalenderdatum mit führenden Nullen", () => {
    expect(isoDay(new Date(2026, 0, 5, 23, 59))).toBe("2026-01-05");
    expect(isoDay(new Date(2026, 10, 28, 0, 0))).toBe("2026-11-28");
  });
});
