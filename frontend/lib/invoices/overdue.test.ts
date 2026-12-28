import { describe, expect, it } from "vitest";

import { daysOverdue, isDueDatePassed } from "./overdue";

describe("Überfälligkeit in Schweizer Zeit", () => {
  // 31.12. 23:30 UTC = 01.01. 00:30 in Zürich: der UTC-Tag hinkt hier einen Tag hinterher
  const justAfterMidnightInZurich = new Date("2026-12-31T23:30:00Z");

  it("der UTC-Tag (frühere Berechnung) hinkt in diesem Fenster einen Tag hinterher", () => {
    expect(justAfterMidnightInZurich.toISOString().slice(0, 10)).toBe("2026-12-31");
  });

  it("am Tag nach der Fälligkeit ist die Rechnung ab Mitternacht Schweizer Zeit überfällig", () => {
    expect(isDueDatePassed("2026-12-31", justAfterMidnightInZurich)).toBe(true);
    expect(daysOverdue("2026-12-31", justAfterMidnightInZurich)).toBe(1);
  });

  it("am Fälligkeitstag selbst ist sie nicht überfällig", () => {
    expect(isDueDatePassed("2027-01-01", justAfterMidnightInZurich)).toBe(false);
    expect(daysOverdue("2027-01-01", justAfterMidnightInZurich)).toBe(0);
  });

  it("ohne Fälligkeit nie überfällig", () => {
    expect(isDueDatePassed(null)).toBe(false);
  });
});
