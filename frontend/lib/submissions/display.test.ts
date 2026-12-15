import { describe, expect, it } from "vitest";

import { assignmentAudience, assignmentLine, assignmentTiming, doneTotal, elementFilterCounts, elementFilterKind } from "./display";
import type { SubmissionAssignment } from "@/types/api";

// t-Ersatz: Schlüssel plus Werte, damit die Auswahl der Texte sichtbar wird
const t = (key: string, values?: Record<string, string | number>) => (values ? `${key}(${Object.entries(values).map(([k, v]) => `${k}=${v}`).join(",")})` : key);

function assignment(values: Partial<SubmissionAssignment>): SubmissionAssignment {
  return {
    id: "a", tenant_id: "t", title: "Anlassberichte", description: null, public_slug: "anlassberichte", source_type: "events",
    tag_filter: null, offset_days_before: null, offset_days_after: null, cycle_config_id: null, cycle_offsets: [],
    list_definition_id: null, deadline: null, allowed_file_types: [], max_files_per_element: null, max_file_size_mb: 25,
    sort_order: "date", auto_close: "never", responsible_participant_source: null, link_ids: [], created_at: "", updated_at: "",
    ...values,
  } as SubmissionAssignment;
}

describe("assignmentAudience / assignmentTiming", () => {
  it("beschreibt Termin-Abgaben ohne Fachbegriffe", () => {
    const a = assignment({ tag_filter: "Teamanlass", offset_days_before: 0, offset_days_after: 14 });
    expect(assignmentAudience(a, t)).toBe("display.audience.eventsTagged(tag=Teamanlass)");
    // «0 Tage vorher» wird nicht genannt
    expect(assignmentTiming(a, t)).toBe("display.timing.eventsAfter(after=14)");
    expect(assignmentTiming(assignment({ offset_days_before: 3, offset_days_after: 2 }), t)).toBe("display.timing.eventsBoth(before=3,after=2)");
    expect(assignmentTiming(assignment({ offset_days_before: 3 }), t)).toBe("display.timing.eventsBefore(before=3)");
    expect(assignmentTiming(assignment({}), t)).toBe("display.timing.openUntilClosed");
    // Zeile unter dem Titel der Karte: kurze Form («jeweils bis 14 Tage danach», 1.17)
    expect(assignmentLine(a, t)).toBe("display.audience.eventsTagged(tag=Teamanlass) · display.timingLine.eventsAfter(after=14)");
  });

  it("nimmt bei Listen den Namen und die Frist, bei Einzelabgaben den spätesten Stichtag", () => {
    const list = assignment({ source_type: "list", list_name: "Sponsoring", deadline: "2027-07-04" });
    expect(assignmentLine(list, t)).toBe("display.audience.listNamed(name=Sponsoring) · display.timingLine.until(date=04.07.2027)");
    expect(assignmentAudience(list, t, { listName: "Sponsoren" })).toBe("display.audience.listNamed(name=Sponsoren)");
    const manual = assignment({
      source_type: "manual",
      manual_elements: [
        { id: "1", element_ref: "manual", name: "A", window_start: null, window_end: "2027-02-01", is_default: true, responsible_participant_ids: [] },
        { id: "2", element_ref: "manual-2", name: "B", window_start: null, window_end: "2027-01-15", is_default: false, responsible_participant_ids: [] },
      ],
    });
    expect(assignmentLine(manual, t)).toBe("display.audience.manual(count=2) · display.timingLine.until(date=01.02.2027)");
    // Ein Element ohne Stichtag: offen, bis man sie schliesst
    const open = assignment({ source_type: "manual", manual_elements: [{ ...manual.manual_elements![0], window_end: null }, manual.manual_elements![1]] });
    expect(assignmentTiming(open, t)).toBe("display.timing.openUntilClosed");
    expect(assignmentAudience(assignment({ source_type: "manual", manual_elements: [] }), t)).toBe("display.audience.once");
  });
});

describe("doneTotal", () => {
  it("zählt geprüfte, geschlossene und gerade geprüfte Einreichungen, keine infizierten", () => {
    expect(doneTotal({ submitted: 2, closed: 1, quarantine: 1, infected: 3, total: 9 })).toEqual({ done: 4, total: 9 });
    expect(doneTotal(undefined)).toBeNull();
  });
});

describe("elementFilterKind", () => {
  const today = "2026-12-11";
  it("ordnet Abgabefelder den Filtern Fehlt, Abgegeben und Noch nicht offen zu", () => {
    const elements = [
      { status: "submitted" as const, window_start: null, window_end: null },
      { status: "closed" as const, window_start: null, window_end: null },
      { status: "open" as const, window_start: "2026-12-01", window_end: "2026-12-20" },
      { status: "open" as const, window_start: "2026-11-01", window_end: "2026-11-10" },
      { status: "open" as const, window_start: "2027-01-10", window_end: "2027-01-20" },
    ];
    expect(elements.map((element) => elementFilterKind(element, today))).toEqual(["done", "done", "missing", "missing", "upcoming"]);
    expect(elementFilterCounts(elements, today)).toEqual({ all: 5, missing: 2, done: 2, upcoming: 1 });
  });
});
