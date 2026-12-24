import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { applySourceMark, findQuoteRange, markScope, normalizeForMatch, peekSourceMark, storeSourceMark } from "./source-mark";

const BLOCK = "11111111-2222-3333-4444-555555555555";

describe("Fundstelle auf hocX-Seiten (1.19)", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    document.body.innerHTML = "";
  });
  afterEach(() => vi.useRealTimers());

  it("merkt die Stelle nur im sessionStorage und nur für den Pfad", () => {
    storeSourceMark(`/protocols/${BLOCK}`, { quote: "Zelt bestellt", block: BLOCK, element: "kein-uuid" });
    const mark = peekSourceMark(`/protocols/${BLOCK}`);
    expect(mark).toMatchObject({ quote: "Zelt bestellt", block: BLOCK, element: null });
    expect(peekSourceMark("/todos")).toBeNull();
    expect(window.location.href).not.toContain("Zelt");
  });

  it("verfällt nach kurzer Zeit", () => {
    vi.useFakeTimers();
    storeSourceMark("/todos", { quote: "x y z" });
    vi.setSystemTime(Date.now() + 3 * 60_000);
    expect(peekSourceMark("/todos")).toBeNull();
  });

  it("findet den Ausschnitt über Knoten, Gross/klein und Leerraum hinweg", () => {
    document.body.innerHTML = `<main><section data-block-id="${BLOCK}"><p>Das <strong>Sommerlager</strong>\n  2027 findet in   Hasliberg statt.</p></section></main>`;
    const range = findQuoteRange(document.body, "das sommerlager 2027 findet in hasliberg");
    expect(range?.toString().replace(/\s+/g, " ")).toBe("Das Sommerlager 2027 findet in Hasliberg");
    expect(findQuoteRange(document.body, "nicht vorhanden")).toBeNull();
    expect(normalizeForMatch("  A\n B ").norm).toBe("a b ");
  });

  it("markiert den Block, setzt den Fokus und Escape entfernt die Markierung", () => {
    document.body.innerHTML = `<main><section data-block-id="${BLOCK}"><p>Kassierin ist Lea.</p></section></main>`;
    const scope = markScope(document, { block: BLOCK, element: null })!;
    const result = applySourceMark(scope, "Kassierin ist Lea", { allowSection: false, preciseScope: true });
    expect(result.found).toBe("quote");
    expect(scope.classList.contains("source-mark-target")).toBe(true);
    expect(document.activeElement).toBe(scope);
    scope.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(scope.classList.contains("source-mark-target")).toBe(false);
    expect(scope.hasAttribute("tabindex")).toBe(false);
  });

  it("Rückfall: ganzer Abschnitt, wenn der Ausschnitt fehlt; auf der ganzen Seite nichts", () => {
    document.body.innerHTML = `<main><section data-block-id="${BLOCK}"><p>Anderer Text.</p></section></main>`;
    const scope = markScope(document, { block: BLOCK, element: null })!;
    expect(applySourceMark(scope, "fehlt hier", { allowSection: true }).found).toBe("section");
    const page = markScope(document, { block: null, element: null })!;
    expect(applySourceMark(page, "fehlt hier", { allowSection: false }).found).toBe("none");
  });

  it("wählt den Text in einem Eingabefeld aus (Pendenz im Dialog)", () => {
    document.body.innerHTML = `<main><p>Liste</p></main><div role="dialog"><input value="Anna bestellt das Zelt" /></div>`;
    const result = applySourceMark(markScope(document, { block: null, element: null })!, "bestellt das Zelt", { allowSection: false });
    const input = document.querySelector("input")!;
    expect(result.found).toBe("field");
    expect(document.activeElement).toBe(input);
    expect(input.value.slice(input.selectionStart!, input.selectionEnd!)).toBe("bestellt das Zelt");
  });
});
