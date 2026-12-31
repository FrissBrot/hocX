import { act, render } from "@testing-library/react";
import { loadMessages as loadCatalog } from "@/i18n/load-messages";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next-intl", async (importOriginal) => {
  const actual = await importOriginal<typeof import("next-intl")>();
  const path = await import("node:path");
  const messages = loadCatalog(path.join(process.cwd(), "messages"), "de");
  return {
    ...actual,
    useTranslations: (namespace?: string) => actual.createTranslator({ locale: "de", messages, namespace }),
  };
});

const showToastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));

import { SourceMarkLayer } from "./source-mark-layer";

const BLOCK = "11111111-2222-3333-4444-555555555555";
const KEY = "hocx-source-mark";

function storeMark() {
  window.sessionStorage.setItem(KEY, JSON.stringify({ path: window.location.pathname, quote: "Sommerlager findet statt", block: BLOCK,
    element: null, at: Date.now() }));
}

describe("SourceMarkLayer (1.19, Quellen markieren)", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    document.body.innerHTML = `<main><section data-block-id="${BLOCK}"><p>Das Sommerlager findet statt.</p></section></main>`;
    vi.useFakeTimers();
  });
  afterEach(() => vi.useRealTimers());

  it("bleibt ohne anstehende Stelle untätig (kein Fokus, keine Abfragen)", () => {
    const peek = vi.spyOn(Storage.prototype, "getItem");
    const before = document.activeElement;
    render(<SourceMarkLayer />);
    const calls = peek.mock.calls.length;
    act(() => { vi.advanceTimersByTime(6_000); });
    expect(peek.mock.calls.length).toBe(calls);
    expect(document.activeElement).toBe(before);
    expect(document.querySelector(".source-mark-target")).toBeNull();
    peek.mockRestore();
  });

  it("markiert die Stelle und legt sie zurück, wenn die Seite gleich neu eingehängt wird", () => {
    storeMark();
    const first = render(<SourceMarkLayer />);
    const block = document.querySelector<HTMLElement>(`[data-block-id="${BLOCK}"]`)!;
    expect(block.classList.contains("source-mark-target")).toBe(true);
    expect(window.sessionStorage.getItem(KEY)).toBeNull();
    first.unmount();
    expect(block.classList.contains("source-mark-target")).toBe(false);
    // Neu eingehängt (Hydration, Wechsel der Ansicht): dieselbe Stelle wird wieder markiert
    render(<SourceMarkLayer />);
    expect(block.classList.contains("source-mark-target")).toBe(true);
  });

  it("legt eine Stelle nach Ablauf der Schonfrist nicht zurück", () => {
    storeMark();
    const first = render(<SourceMarkLayer />);
    act(() => { vi.advanceTimersByTime(6_000); });
    first.unmount();
    expect(window.sessionStorage.getItem(KEY)).toBeNull();
  });

  it("zeigt «Fundstelle markiert» sichtbar mit «Entfernen» (Design Nr. 117)", () => {
    vi.setSystemTime(Date.now() + 60_000);
    showToastMock.mockClear();
    storeMark();
    render(<SourceMarkLayer />);
    const block = document.querySelector<HTMLElement>(`[data-block-id="${BLOCK}"]`)!;
    expect(block.classList.contains("source-mark-target")).toBe(true);
    expect(showToastMock).toHaveBeenCalledWith("Fundstelle markiert. Escape entfernt die Markierung.", "info", expect.objectContaining({ action: expect.objectContaining({ label: "Entfernen" }) }));
    act(() => { showToastMock.mock.calls[0][2].action.onClick(); });
    expect(block.classList.contains("source-mark-target")).toBe(false);
  });
});
