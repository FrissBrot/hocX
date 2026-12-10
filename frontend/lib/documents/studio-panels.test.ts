import { afterEach, describe, expect, it, vi } from "vitest";

import { initialStudioPanels, readStudioPanels, STUDIO_PANELS_STORAGE_KEY, writeStudioPanels } from "@/lib/documents/studio-panels";

function mockMatchMedia(matches: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches, media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
}

describe("studio-panels", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it("starts in focus on laptop widths without a stored state", () => {
    mockMatchMedia(true);
    expect(initialStudioPanels()).toEqual({ left: false, right: false });
  });

  it("starts with both sidebars open on wide screens", () => {
    mockMatchMedia(false);
    expect(initialStudioPanels()).toEqual({ left: true, right: true });
  });

  it("prefers the stored state and ignores broken values", () => {
    mockMatchMedia(true);
    writeStudioPanels({ left: true, right: false });
    expect(initialStudioPanels()).toEqual({ left: true, right: false });
    window.localStorage.setItem(STUDIO_PANELS_STORAGE_KEY, "{\"left\":1}");
    expect(readStudioPanels()).toBeNull();
    window.localStorage.setItem(STUDIO_PANELS_STORAGE_KEY, "kein json");
    expect(readStudioPanels()).toBeNull();
  });
});
