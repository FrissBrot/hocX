import { readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

// Querreview 1.14, Funde 5 und 9: Layout-Regeln, die sich in jsdom nicht rendern lassen, als Textprüfung
// der Stylesheets. Die Lage im Browser prüft e2e/navigation-rail.spec.ts.
const read = (file: string) => readFileSync(path.join(__dirname, file), "utf8");
const tokenValue = (css: string, name: string) => Number(new RegExp(`--${name}:\\s*(\\d+)`).exec(css)?.[1]);

describe("App-Navigation: Hülle und Ebenen", () => {
  it("macht .sidebar-slot überall zur Hülle, auch im Schreibmodus (kein zusätzliches Grid-Kind)", () => {
    const css = read("app-nav.css");
    expect(css).toMatch(/^\.sidebar-slot \{ display: contents; \}/m);
    expect(css).not.toMatch(/^\.app-frame-nav \.sidebar-slot \{ display: contents; \}/m);
  });

  it("legt die ausgeklappte Navigation über Sticky-Leisten und Flyouts, unter Popovers und Dialoge", () => {
    const tokens = read("../tokens.css");
    const sidebar = tokenValue(tokens, "z-sidebar");
    const overlay = tokenValue(tokens, "z-sidebar-overlay");
    expect(overlay).toBeGreaterThan(tokenValue(tokens, "z-sticky"));
    expect(overlay).toBeGreaterThan(tokenValue(tokens, "z-flyout"));
    expect(sidebar).toBeGreaterThan(overlay);
    expect(sidebar).toBeLessThan(tokenValue(tokens, "z-popover"));
  });
});
