import { describe, expect, it } from "vitest";

import { MAX_REMINDER_TIMES, REMINDER_DAY_OPTIONS, normalizeReminderDays } from "./event-reminder-settings";

describe("Erinnerungen an Sitzungen (1.19 D2)", () => {
  it("ordnet Zeitpunkte absteigend, ohne Doppel, höchstens drei", () => {
    expect(normalizeReminderDays([1, 7, 2, 7])).toEqual([7, 2, 1]);
    expect(normalizeReminderDays([1, 2, 3, 4])).toHaveLength(MAX_REMINDER_TIMES);
  });

  it("bietet nur Tage zwischen 1 und 30 an", () => {
    expect(REMINDER_DAY_OPTIONS.every((day) => day >= 1 && day <= 30)).toBe(true);
  });
});
