import { describe, expect, it } from "vitest";

import { EVENT_IMPORT_FIELDS, eventCsvTargetFields } from "./event-import-dialog";

describe("eventCsvTargetFields", () => {
  const tPdf = (key: string) => `[${key}]`;

  it("bietet alle Felder des Exportformats an, Titel und Startdatum als Pflicht", () => {
    const targets = eventCsvTargetFields(tPdf, (_field, fallback) => fallback, () => false);
    expect(targets.map((target) => target.field)).toEqual([...EVENT_IMPORT_FIELDS]);
    expect(targets.filter((target) => target.required).map((target) => target.field)).toEqual(["title", "event_date"]);
    expect(targets[0].label).toBe("[eventImport.col.title]");
  });

  it("nimmt den eigenen Namen eines Spezialfelds und lässt ausgeblendete weg", () => {
    const targets = eventCsvTargetFields(
      tPdf,
      (field, fallback) => (field === "spezial_count1" ? "Anzahl Kinder" : fallback),
      (field) => field === "spezial_text2",
    );
    expect(targets.find((target) => target.field === "spezial_count1")?.label).toBe("Anzahl Kinder");
    expect(targets.some((target) => target.field === "spezial_text2")).toBe(false);
  });
});
