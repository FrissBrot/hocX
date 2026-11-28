import { describe, expect, it } from "vitest";

import { mergeServerElements } from "@/lib/collab/merge-elements";
import type { ProtocolElement } from "@/types/api";

type Block = ProtocolElement["blocks"][number];

function block(id: string, overrides: Partial<Block> = {}): Block {
  return {
    id,
    element_type_code: "text",
    text_content: "",
    configuration_snapshot_json: {},
    config_version: 1,
    ...overrides,
  } as Block;
}

function element(id: string, sortIndex: number, blocks: Block[], overrides: Partial<ProtocolElement> = {}): ProtocolElement {
  return { id, sort_index: sortIndex, section_name_snapshot: id, blocks, ...overrides } as ProtocolElement;
}

const none = { keepText: () => false, keepConfig: () => false };

describe("mergeServerElements", () => {
  it("übernimmt Text und Konfiguration unveränderter Blöcke vom Server", () => {
    const current = [element("e1", 1, [block("b1", { text_content: "alt" })])];
    const fresh = [element("e1", 1, [block("b1", { text_content: "neu", config_version: 4, configuration_snapshot_json: { a: 1 } })])];
    const result = mergeServerElements(current, fresh, none);
    expect(result.elements[0].blocks[0].text_content).toBe("neu");
    expect(result.elements[0].blocks[0].configuration_snapshot_json).toEqual({ a: 1 });
    expect(result.textUpdates.get("b1")).toBe("neu");
    expect(result.configVersions.get("b1")).toBe(4);
  });

  it("behält den lokalen Text eines Blocks mit ungespeicherter Änderung", () => {
    const current = [element("e1", 1, [block("b1", { text_content: "meins" }), block("b2", { text_content: "alt" })])];
    const fresh = [element("e1", 1, [block("b1", { text_content: "fremd" }), block("b2", { text_content: "neu" })])];
    const result = mergeServerElements(current, fresh, { keepText: (id) => id === "b1", keepConfig: () => false });
    expect(result.elements[0].blocks.map((item) => item.text_content)).toEqual(["meins", "neu"]);
    expect(result.textUpdates.has("b1")).toBe(false);
    expect(result.textUpdates.get("b2")).toBe("neu");
  });

  it("behält die lokale Konfiguration, solange eine eigene Speicherung läuft", () => {
    const current = [element("e1", 1, [block("b1", { element_type_code: "matrix", configuration_snapshot_json: { rows: 2 }, config_version: 3 })])];
    const fresh = [element("e1", 1, [block("b1", { element_type_code: "matrix", configuration_snapshot_json: { rows: 1 }, config_version: 5 })])];
    const result = mergeServerElements(current, fresh, { keepText: () => false, keepConfig: () => true });
    expect(result.elements[0].blocks[0].configuration_snapshot_json).toEqual({ rows: 2 });
    expect(result.elements[0].blocks[0].config_version).toBe(3);
    expect(result.configVersions.has("b1")).toBe(false);
  });

  it("entfernt gelöschte und ergänzt neue Punkte und Blöcke, Reihenfolge vom Server", () => {
    const current = [element("e1", 1, [block("b1"), block("weg")]), element("gelöscht", 2, [block("b9")])];
    const fresh = [
      element("e3", 2, [block("b3", { text_content: "neu im neuen Punkt" })]),
      element("e1", 5, [block("b1"), block("b2", { text_content: "neuer Block" })], { section_name_snapshot: "Umbenannt" }),
    ];
    const result = mergeServerElements(current, fresh, none);
    expect(result.elements.map((item) => item.id)).toEqual(["e3", "e1"]);
    expect(result.elements[1].section_name_snapshot).toBe("Umbenannt");
    expect(result.elements[1].blocks.map((item) => item.id)).toEqual(["b1", "b2"]);
    expect(result.textUpdates.get("b2")).toBe("neuer Block");
    expect(result.textUpdates.get("b3")).toBe("neu im neuen Punkt");
  });

  it("meldet keine Textübernahme für Blöcke ohne Text", () => {
    const current = [element("e1", 1, [block("b1", { element_type_code: "todo" })])];
    const result = mergeServerElements(current, [element("e1", 1, [block("b1", { element_type_code: "todo" })])], none);
    expect(result.textUpdates.size).toBe(0);
  });
});
