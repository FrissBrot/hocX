import { describe, expect, it } from "vitest";

import { boxHint, splitOpenAssignments } from "@/lib/submissions/box-availability";
import type { AssignmentSummary, SubmissionBoxAvailability } from "@/types/api";

function summary(box: Partial<SubmissionBoxAvailability>): AssignmentSummary {
  return {
    submitted: 0, closed: 0, quarantine: 0, infected: 0, total: 3,
    box: { open: 0, upcoming: 0, expired: 0, closed: 0, next_opens_on: null, last_window_end: null, ...box },
  };
}

describe("boxHint", () => {
  it("kein Hinweis, solange ein Element einreichbar ist", () => {
    expect(boxHint(summary({ open: 1, expired: 5 }), false)).toBeNull();
  });

  it("öffnet später: frühester Beginn", () => {
    expect(boxHint(summary({ upcoming: 2, expired: 1, next_opens_on: "2026-12-12" }), false)).toEqual({
      kind: "upcoming", opensOn: "2026-12-12", count: 2,
    });
  });

  it("abgelaufen, wenn nichts mehr öffnet", () => {
    expect(boxHint(summary({ expired: 2, closed: 1, last_window_end: "2026-06-15" }), false)).toEqual({
      kind: "expired", count: 2, lastWindowEnd: "2026-06-15",
    });
  });

  it("kein Hinweis bei abgeschlossenen, nur geschlossenen oder noch nicht geladenen Abgaben", () => {
    expect(boxHint(summary({ expired: 2 }), true)).toBeNull();
    expect(boxHint(summary({ closed: 3 }), false)).toBeNull();
    expect(boxHint(undefined, false)).toBeNull();
    // ältere Antwort ohne «box»
    expect(boxHint({ submitted: 0, closed: 0, quarantine: 0, infected: 0, total: 1 } as AssignmentSummary, false)).toBeNull();
  });
});

describe("splitOpenAssignments", () => {
  it("abgelaufene Abgaben getrennt, abgeschlossene gar nicht", () => {
    const assignments = [
      { id: "a", completed_at: null },
      { id: "b", completed_at: null },
      { id: "c", completed_at: "2026-11-01T00:00:00Z" },
      { id: "d", completed_at: null },
    ];
    const result = splitOpenAssignments(assignments, {
      a: summary({ open: 1 }),
      b: summary({ expired: 3 }),
      c: summary({ expired: 1 }),
      d: summary({ upcoming: 1 }),
    });
    expect(result.active.map((item) => item.id)).toEqual(["a", "d"]);
    expect(result.expired.map((item) => item.id)).toEqual(["b"]);
  });
});
