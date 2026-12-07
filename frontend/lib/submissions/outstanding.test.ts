import { describe, expect, it } from "vitest";

import { dayMonthShort, elementOutstanding, outstandingChips, swissTodayIso } from "./outstanding";
import type { AssignmentSummary } from "@/types/api";

function summary(outstanding: AssignmentSummary["outstanding"]): AssignmentSummary {
  return { submitted: 0, closed: 0, quarantine: 0, infected: 0, total: 9, outstanding };
}

describe("outstandingChips", () => {
  it("lists only states with elements, in fixed order, with the next opening date", () => {
    const chips = outstandingChips(summary({ open: 3, overdue: 0, upcoming: 4, next_opens_on: "2026-12-14" }));
    expect(chips).toEqual([
      { kind: "open", count: 3, opensOn: null },
      { kind: "upcoming", count: 4, opensOn: "2026-12-14" },
    ]);
  });

  it("is empty for completed assignments, older answers and nothing outstanding", () => {
    expect(outstandingChips(summary({ open: 1, overdue: 1, upcoming: 0, next_opens_on: null }), true)).toEqual([]);
    expect(outstandingChips(summary(undefined))).toEqual([]);
    expect(outstandingChips(undefined)).toEqual([]);
    expect(outstandingChips(summary({ open: 0, overdue: 0, upcoming: 0, next_opens_on: null }))).toEqual([]);
  });
});

describe("elementOutstanding", () => {
  const today = "2026-12-05";
  const el = (status: "open" | "submitted" | "closed", window_start: string | null, window_end: string | null) => ({ status, window_start, window_end });

  it("matches the backend rule per window", () => {
    expect(elementOutstanding(el("open", null, null), today)).toBe("open");
    expect(elementOutstanding(el("open", "2026-12-01", "2026-12-05"), today)).toBe("open");
    expect(elementOutstanding(el("open", null, "2026-12-04"), today)).toBe("overdue");
    expect(elementOutstanding(el("open", "2026-12-06", null), today)).toBe("upcoming");
  });

  it("never counts submitted or closed elements and never overdue with keep-open", () => {
    expect(elementOutstanding(el("submitted", null, "2026-12-01"), today)).toBeNull();
    expect(elementOutstanding(el("closed", null, "2026-12-01"), today)).toBeNull();
    expect(elementOutstanding(el("open", null, "2026-12-01"), today, true)).toBe("open");
  });
});

describe("dates", () => {
  it("formats TT.MM. and computes today in Swiss time", () => {
    expect(dayMonthShort("2026-03-07")).toBe("07.03.");
    // 23:30 UTC am 31.12. ist in Zürich schon der 1.1.
    expect(swissTodayIso(new Date("2026-12-31T23:30:00Z"))).toBe("2027-01-01");
  });
});
