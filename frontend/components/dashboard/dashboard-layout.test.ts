import { describe, expect, it } from "vitest";

import { addWidget, hideWidget, moveWidget, packSpans, resizeWidget } from "./dashboard-layout";
import type { DashboardLayoutItem } from "./dashboard-types";

const layout: DashboardLayoutItem[] = [
  { id: "session", size: "L" },
  { id: "todos", size: "M" },
  { id: "agenda", size: "M" },
];

describe("packSpans", () => {
  it("füllt jede Zeile auf 12 Spalten", () => {
    // L (8) + M (6) passt nicht: L wird auf 12 verbreitert, dann M + M
    expect(packSpans(["L", "M", "M"])).toEqual([12, 6, 6]);
    expect(packSpans(["L", "S", "M", "M"])).toEqual([8, 4, 6, 6]);
    // letzte Zeile halb voll: das letzte Widget nimmt den Rest
    expect(packSpans(["M", "M", "S"])).toEqual([6, 6, 12]);
    expect(packSpans([])).toEqual([]);
  });
});

describe("Anpassen", () => {
  it("verschiebt innerhalb der Grenzen", () => {
    expect(moveWidget(layout, 1, -1).map((item) => item.id)).toEqual(["todos", "session", "agenda"]);
    expect(moveWidget(layout, 2, 1)).toBe(layout);
    expect(moveWidget(layout, 0, -1)).toBe(layout);
  });

  it("blendet aus, fügt nur einmal hinzu und ändert die Grösse", () => {
    expect(hideWidget(layout, "todos").map((item) => item.id)).toEqual(["session", "agenda"]);
    expect(addWidget(layout, { id: "todos", size: "S" })).toBe(layout);
    expect(addWidget(layout, { id: "files", size: "M" }).at(-1)).toEqual({ id: "files", size: "M" });
    expect(resizeWidget(layout, "agenda", "XL")[2]).toEqual({ id: "agenda", size: "XL" });
  });
});
