import { describe, expect, it } from "vitest";

import { finesAwareText } from "@/lib/fines-access";
import { hasOnlyFineBlocks, isFineBlock, isFineDefinitionBlock, isFineOnlyDefinition } from "@/lib/protocol/fine-blocks";

describe("fine-blocks", () => {
  it("erkennt Bussenliste und Bussen-Diagramme", () => {
    expect(isFineBlock({ element_type_code: "fine_list" })).toBe(true);
    expect(isFineBlock({ element_type_code: "chart", configuration_snapshot_json: { chart_type: "fines_by_type" } })).toBe(true);
    expect(isFineBlock({ element_type_code: "chart", configuration_snapshot_json: { chart_type: "todos" } })).toBe(false);
    // Anwesenheit bleibt sichtbar, nur ihre Bussen-Teile fallen weg
    expect(isFineBlock({ element_type_code: "attendance", configuration_snapshot_json: { fines_enabled: true } })).toBe(false);
  });

  it("meldet Punkte, die nur aus Bussen-Blöcken bestehen", () => {
    expect(hasOnlyFineBlocks([{ element_type_code: "fine_list" }])).toBe(true);
    expect(hasOnlyFineBlocks([{ element_type_code: "fine_list" }, { element_type_code: "text" }])).toBe(false);
    expect(hasOnlyFineBlocks([])).toBe(false);
  });
});

describe("Bausteine und Vorlagen-Punkte (element_type_id)", () => {
  it("erkennt Bussenliste und Bussen-Diagramm", () => {
    expect(isFineDefinitionBlock({ element_type_id: 14 })).toBe(true);
    expect(isFineDefinitionBlock({ element_type_id: 15, configuration_json: { chart_type: "fines_by_type" } })).toBe(true);
    expect(isFineDefinitionBlock({ element_type_id: 15, configuration_json: { chart_type: "attendance_rate" } })).toBe(false);
    expect(isFineDefinitionBlock({ element_type_id: 9 })).toBe(false);
  });

  it("nur Bussen-Blöcke: ausblenden; gemischt oder leer: zeigen", () => {
    expect(isFineOnlyDefinition([{ element_type_id: 14 }])).toBe(true);
    expect(isFineOnlyDefinition([{ element_type_id: 14 }, { element_type_id: 1 }])).toBe(false);
    expect(isFineOnlyDefinition([])).toBe(false);
  });
});

describe("finesAwareText", () => {
  const messages: Record<string, string> = { "a.description": "mit Bussen", "a.descriptionNoFines": "ohne", "b.description": "nur eine" };
  const t = Object.assign((key: string) => messages[key] ?? key, { has: (key: string) => key in messages });

  it("nimmt bei aus die Variante ohne Bussen, sonst den normalen Text", () => {
    expect(finesAwareText(t, "a.description", false)).toBe("ohne");
    expect(finesAwareText(t, "a.description", true)).toBe("mit Bussen");
    expect(finesAwareText(t, "b.description", false)).toBe("nur eine");
  });
});
