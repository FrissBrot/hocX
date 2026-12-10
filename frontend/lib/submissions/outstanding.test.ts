import { describe, expect, it } from "vitest";

import {
  cannotSubmitText,
  dayMonthShort,
  daysUntil,
  elementOutstanding,
  elementStateKind,
  missingCount,
  nextClosesInDays,
  outstandingChips,
  swissTodayIso,
} from "./outstanding";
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

describe("Übersicht 1.14", () => {
  const withOutstanding = (outstanding: AssignmentSummary["outstanding"]) => summary(outstanding);

  it("rechnet Tage bis zum nächsten Schliessen, heute = 0, vorbei = keine Zeile", () => {
    expect(daysUntil("2026-12-15", "2026-12-10")).toBe(5);
    expect(nextClosesInDays(withOutstanding({ open: 1, overdue: 0, upcoming: 0, next_opens_on: null, next_closes_on: "2026-12-15" }), "2026-12-10")).toBe(5);
    expect(nextClosesInDays(withOutstanding({ open: 1, overdue: 0, upcoming: 0, next_opens_on: null, next_closes_on: "2026-12-10" }), "2026-12-10")).toBe(0);
    expect(nextClosesInDays(withOutstanding({ open: 1, overdue: 0, upcoming: 0, next_opens_on: null, next_closes_on: "2026-12-01" }), "2026-12-10")).toBeNull();
    expect(nextClosesInDays(withOutstanding({ open: 1, overdue: 0, upcoming: 0, next_opens_on: null, next_closes_on: "2026-12-15" }), "2026-12-10", true)).toBeNull();
    expect(nextClosesInDays(withOutstanding({ open: 1, overdue: 0, upcoming: 0, next_opens_on: null }), "2026-12-10")).toBeNull();
  });

  it("«N fehlt noch» nur, wenn nichts mehr später öffnet und nur wenige fehlen", () => {
    expect(missingCount(withOutstanding({ open: 0, overdue: 1, upcoming: 0, next_opens_on: null }))).toBe(1);
    expect(missingCount(withOutstanding({ open: 2, overdue: 1, upcoming: 0, next_opens_on: null }))).toBe(3);
    expect(missingCount(withOutstanding({ open: 4, overdue: 0, upcoming: 0, next_opens_on: null }))).toBeNull();
    expect(missingCount(withOutstanding({ open: 1, overdue: 0, upcoming: 2, next_opens_on: null }))).toBeNull();
    expect(missingCount(withOutstanding({ open: 0, overdue: 0, upcoming: 0, next_opens_on: null }))).toBeNull();
    expect(missingCount(withOutstanding({ open: 1, overdue: 0, upcoming: 0, next_opens_on: null }), true)).toBeNull();
  });

  it("Status je Abgabefeld: eingereicht, geschlossen, offen, überfällig, öffnet später", () => {
    const today = "2026-12-10";
    expect(elementStateKind({ status: "submitted", window_start: null, window_end: "2026-12-01" }, today)).toBe("submitted");
    expect(elementStateKind({ status: "closed", window_start: null, window_end: null }, today)).toBe("closed");
    expect(elementStateKind({ status: "open", window_start: "2026-12-12", window_end: null }, today)).toBe("upcoming");
    expect(elementStateKind({ status: "open", window_start: null, window_end: "2026-12-09" }, today)).toBe("overdue");
    expect(elementStateKind({ status: "open", window_start: null, window_end: "2026-12-09" }, today, true)).toBe("open");
    expect(elementStateKind({ status: "open", window_start: null, window_end: null }, today)).toBe("open");
  });

  it("Text für Personen ohne Login nennt die übrigen als Anzahl", () => {
    const t = (key: string, values?: Record<string, string | number>) => `${key}:${JSON.stringify(values)}`;
    expect(cannotSubmitText(t, 2, ["A", "B"])).toBe('cards.cannotSubmitNames:{"names":"A, B"}');
    expect(cannotSubmitText(t, 25, ["A", "B"])).toBe('cards.cannotSubmitNamesMore:{"names":"A, B","count":23}');
  });
});
