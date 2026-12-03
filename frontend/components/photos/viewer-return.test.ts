import { afterEach, describe, expect, it, vi } from "vitest";

import { returnFromViewer, revealDelta, tilePreview } from "./viewer-return";

function tile(id: string, top: number, height = 150) {
  const element = document.createElement("div");
  element.className = "photo-tile";
  element.dataset.photoId = id;
  const preview = document.createElement("button");
  preview.className = "photo-tile-preview";
  preview.getBoundingClientRect = () => ({ top, bottom: top + height, left: 0, right: 100, width: 100, height, x: 0, y: top, toJSON: () => ({}) });
  element.append(preview);
  document.body.append(element);
  return preview;
}

describe("Rückkehr aus der Foto-Ansicht", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    vi.restoreAllMocks();
  });

  it("scrollt nur, wenn die Kachel nicht ganz sichtbar ist, und dann minimal", () => {
    expect(revealDelta({ top: 100, bottom: 250 }, 800)).toBe(0);
    expect(revealDelta({ top: -40, bottom: 110 }, 800)).toBe(-56);
    expect(revealDelta({ top: 760, bottom: 910 }, 800)).toBe(126);
    // höher als das Fenster: oben bündig
    expect(revealDelta({ top: 900, bottom: 2000 }, 800)).toBe(884);
  });

  it("stellt ohne Blättern die alte Position her und fokussiert die Kachel ohne Scrollen", () => {
    const preview = tile("a", 300);
    const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    const scrollBy = vi.spyOn(window, "scrollBy").mockImplementation(() => {});
    const focus = vi.spyOn(preview, "focus");
    expect(returnFromViewer({ openedId: "a", scrollY: 1234 }, "a")).toBe(preview);
    expect(scrollTo).toHaveBeenCalledWith({ top: 1234, behavior: "instant" });
    expect(scrollBy).not.toHaveBeenCalled();
    expect(focus).toHaveBeenCalledWith({ preventScroll: true });
    expect(document.activeElement).toBe(preview);
  });

  it("holt nach dem Blättern die Kachel des letzten Fotos ins Bild, sonst nicht", () => {
    tile("a", 300);
    const below = tile("b", 900);
    const visible = tile("c", 400);
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    const scrollBy = vi.spyOn(window, "scrollBy").mockImplementation(() => {});
    Object.defineProperty(window, "innerHeight", { value: 800, configurable: true });

    expect(returnFromViewer({ openedId: "a", scrollY: 500 }, "b")).toBe(below);
    expect(scrollBy).toHaveBeenCalledWith({ top: 266, behavior: "instant" });
    expect(document.activeElement).toBe(below);

    scrollBy.mockClear();
    expect(returnFromViewer({ openedId: "a", scrollY: 500 }, "c")).toBe(visible);
    expect(scrollBy).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(visible);
  });

  it("meldet null, wenn die Kachel nicht gerendert ist (virtualisierte Zeitleiste)", () => {
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    expect(returnFromViewer({ openedId: "a", scrollY: 10 }, "weit-weg")).toBeNull();
    expect(tilePreview("weit-weg")).toBeNull();
  });
});
