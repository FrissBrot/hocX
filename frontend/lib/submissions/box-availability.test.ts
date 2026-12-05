import { describe, expect, it } from "vitest";

import { assignmentLinkState, boxHint, linkState, splitOpenAssignments, windowExpired } from "@/lib/submissions/box-availability";
import type { AssignmentSummary, SubmissionBoxAvailability } from "@/types/api";

function summary(box: Partial<SubmissionBoxAvailability>): AssignmentSummary {
  return {
    submitted: 0, closed: 0, quarantine: 0, infected: 0, total: 3,
    box: { open: 0, upcoming: 0, expired: 0, closed: 0, personal_only: 0, next_opens_on: null, last_window_end: null, ...box },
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

describe("linkState", () => {
  const links = [
    { id: "aktiv", expired: false },
    { id: "alt", expired: true },
  ];
  it("ohne zugeordneten Link, nur abgelaufene, mindestens ein gültiger", () => {
    expect(linkState([], links)).toBe("unassigned");
    expect(linkState(["geloescht"], links)).toBe("unassigned");
    expect(linkState(["alt"], links)).toBe("expired");
    expect(linkState(["alt", "aktiv"], links)).toBe("ok");
  });
});

describe("assignmentLinkState", () => {
  const links = [{ id: "aktiv", expired: false }];
  it("ohne geladene Links (nur ansehen) gilt der Zustand aus dem Backend, nicht die leere Liste", () => {
    expect(assignmentLinkState({ link_ids: ["aktiv"], link_state: "ok" }, [], false)).toBe("ok");
    expect(assignmentLinkState({ link_ids: ["alt"], link_state: "expired" }, [], false)).toBe("expired");
    expect(assignmentLinkState({ link_ids: [], link_state: "unassigned" }, [], false)).toBe("unassigned");
    // Älteres Backend ohne Feld: kein falscher Hinweis
    expect(assignmentLinkState({ link_ids: ["aktiv"] }, [], false)).toBe("ok");
  });
  it("mit geladenen Links (Verwaltung) zählt die lokale Liste", () => {
    expect(assignmentLinkState({ link_ids: ["aktiv"], link_state: "unassigned" }, links, true)).toBe("ok");
    expect(assignmentLinkState({ link_ids: ["weg"], link_state: "ok" }, links, true)).toBe("unassigned");
  });
});

describe("boxHint: Links, keine Elemente, persönlicher Link", () => {
  it("kein aktiver Link geht vor, auch ohne geladene Zusammenfassung", () => {
    expect(boxHint(undefined, false, "unassigned")).toEqual({ kind: "noLink", reason: "unassigned" });
    expect(boxHint(summary({ open: 2 }), false, "expired")).toEqual({ kind: "noLink", reason: "expired" });
    expect(boxHint(summary({ open: 0 }), true, "unassigned")).toBeNull();
  });

  it("ohne Elemente: eigener Hinweis", () => {
    expect(boxHint({ ...summary({}), total: 0 }, false)).toEqual({ kind: "empty" });
  });

  it("nur noch über den persönlichen Link: dezenter Hinweis, keine abgelaufene Gruppe", () => {
    const value = summary({ personal_only: 2, closed: 1 });
    expect(boxHint(value, false)).toEqual({ kind: "personalOnly", count: 2 });
    expect(windowExpired(value)).toBe(false);
    expect(boxHint(summary({ personal_only: 1, open: 1 }), false)).toBeNull();
  });

  it("abgelaufen vor persönlichem Link, Gruppe nur ohne offene/persönliche Elemente", () => {
    expect(boxHint(summary({ expired: 1, personal_only: 1 }), false)?.kind).toBe("expired");
    expect(windowExpired(summary({ expired: 1 }))).toBe(true);
    expect(windowExpired({ ...summary({ expired: 1 }), total: 0 })).toBe(false);
  });
});
