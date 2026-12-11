import { describe, expect, it } from "vitest";

import studio from "@/lib/documents/test/studio-catalog.generated.json";
import type { SimpleCatalog } from "@/lib/documents/api";
import type { TemplateNode } from "@/lib/documents/layout";
import { conditionPreset, getPath, matchSimpleBlock, plainText, setPath, setToggle, setVariant, sizeChoice, sizeFor, textContent, toggleValue, variantValue } from "./simple";

const catalog = studio.catalog.simple as unknown as SimpleCatalog;

describe("simple mode helpers", () => {
  it("matches nodes to the blocks described by the backend", () => {
    expect(matchSimpleBlock(catalog, { id: "p", type: "data_block", component: "protocol_element" })?.key).toBe("protocol");
    expect(matchSimpleBlock(catalog, { id: "t", type: "text", role: "title" })?.key).toBe("title");
    expect(matchSimpleBlock(catalog, { id: "x", type: "text" })?.key).toBe("text");
    expect(matchSimpleBlock(catalog, { id: "d", type: "data_block", component: "fines" })?.key).toBe("data");
    expect(matchSimpleBlock(catalog, { id: "s", type: "section", children: [] })?.key).toBe("group");
    // Farbband im Kopf der Dokumenttyp-Designs: als Gruppe (nur Bedingung, Inhalt im Modus «Erweitert»)
    expect(matchSimpleBlock(catalog, { id: "a", type: "absolute_layer" })?.key).toBe("group");
    expect(matchSimpleBlock(catalog, { id: "w", type: "watermark" })).toBeNull();
  });

  it("reads and writes settings by path without mutating the node", () => {
    const node = { id: "p", type: "data_block", component: "protocol_element", params: { titles_only: false } };
    const next = setPath(node, "params.titles_only", true);
    expect(getPath(next, "params.titles_only")).toBe(true);
    expect(node.params.titles_only).toBe(false);
    const block = matchSimpleBlock(catalog, node)!;
    const setting = block.settings.find((item) => item.key === "session_todos");
    expect(setting && setting.kind === "toggle" ? toggleValue(node, setting) : null).toBe(true);
  });

  it("keeps texts with data fields for the advanced mode", () => {
    expect(plainText({ default: [{ t: "text", v: "Hallo" }, { t: "br" }, { t: "text", v: "Welt" }] })).toBe("Hallo\nWelt");
    expect(plainText({ default: [{ t: "bind", path: "document.title" }] })).toBeNull();
    expect(plainText(textContent("A\nB"))).toBe("A\nB");
  });

  it("recognises preset conditions and block variants", () => {
    expect(conditionPreset(catalog, { id: "s", type: "section", visible_if: catalog.conditions.open_todos })).toBe("open_todos");
    expect(conditionPreset(catalog, { id: "s", type: "section", visible_if: { op: "exists", path: "x" } })).toBe("custom");
    expect(conditionPreset(catalog, { id: "s", type: "section" })).toBeNull();
    const styled = setVariant({ id: "t", type: "data_block", component: "todo_table" }, "todo", "checklist");
    expect(variantValue(styled, "todo")).toBe("checklist");
    expect(setVariant(styled, "todo", "").appearance).toEqual({});
  });
});

describe("Kontextleiste (Designer D2)", () => {
  const status = { key: "open_only", kind: "toggle" as const, path: "params.status", on: "open", off: "all", default: true };
  const size = { key: "size", kind: "size" as const, path: "style.text.size", base: "size_title", options: { large: 1.25, medium: null, small: 0.8 } };
  const node = { id: "n", type: "data_block" } as TemplateNode;

  it("writes on/off values of a toggle and reads them back", () => {
    expect(toggleValue(node, status)).toBe(true);
    const off = setToggle(node, status, false);
    expect(off.params).toEqual({ status: "all" });
    expect(toggleValue(off, status)).toBe(false);
    expect(toggleValue(setToggle(off, status, true), status)).toBe(true);
  });

  it("maps font sizes to steps relative to the corporate design", () => {
    expect(sizeChoice(node, size, 26)).toBe("medium");
    const large = setPath(node, size.path, sizeFor(26, 1.25));
    expect(getPath(large, size.path)).toBe(33);
    expect(sizeChoice(large, size, 26)).toBe("large");
    expect(sizeChoice(setPath(node, size.path, 19), size, 26)).toBe("");
  });
});
