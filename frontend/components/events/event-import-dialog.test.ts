import { describe, expect, it } from "vitest";

import { eventCsvTargetFields } from "./event-import-dialog";

describe("eventCsvTargetFields", () => {
  it("übernimmt Spaltenköpfe und Pflicht aus der Spaltendefinition des Backends", () => {
    const targets = eventCsvTargetFields([
      { field: "title", header: "Titel", format: "text", required: true },
      { field: "spezial_count1", header: "Anzahl Kinder", format: "count", required: false },
      { field: "unbekannt", header: "X", format: "text", required: false },
    ]);
    expect(targets).toEqual([
      { field: "title", label: "Titel", required: true },
      { field: "spezial_count1", label: "Anzahl Kinder", required: undefined },
    ]);
  });
});
