import { describe, expect, it } from "vitest";

import { limitFindings, splitFindings, type CloseCheckFinding } from "./api";

function f(key: string, group: CloseCheckFinding["group"], extra: Partial<CloseCheckFinding> = {}): CloseCheckFinding {
  return { key, rule: key, group, level: "notice", presentation: "normal", block_id: null, element_id: null, object_ref: null, excerpt: "", reason: { code: key, params: {} }, action: { type: "none", prefill: {} }, confidence: 1, source: "local", content_hash: "0".repeat(32), ...extra };
}

describe("Abschluss-Check: Gruppen und Grenze", () => {
  it("setzt leise Hinweise ans Ende ihrer Gruppe", () => {
    const { incomplete, suggestion } = splitFindings([f("a", "incomplete", { level: "hint" }), f("b", "incomplete"), f("c", "suggestion", { presentation: "collapsed" }), f("d", "suggestion")]);
    expect(incomplete.map((item) => item.key)).toEqual(["b", "a"]);
    expect(suggestion.map((item) => item.key)).toEqual(["d", "c"]);
  });

  it("zeigt höchstens fünf Karten, Unvollständig zuerst", () => {
    const all = [...Array.from({ length: 3 }, (_, i) => f(`s${i}`, "suggestion")), ...Array.from({ length: 4 }, (_, i) => f(`i${i}`, "incomplete"))];
    const { shown, hidden } = limitFindings(all, false);
    expect(shown.map((item) => item.key)).toEqual(["i0", "i1", "i2", "i3", "s0"]);
    expect(hidden).toBe(2);
    expect(limitFindings(all, true).hidden).toBe(0);
  });
});
