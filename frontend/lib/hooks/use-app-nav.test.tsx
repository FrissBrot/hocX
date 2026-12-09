import { act, render, screen } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AppNavProvider, isNavRail, NAV_COLLAPSED_STORAGE_KEY, useAppNav, useAppNavState, useForceNavRail } from "@/lib/hooks/use-app-nav";

function mockMatchMedia(narrow: boolean) {
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: narrow,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  })) as unknown as typeof window.matchMedia;
}

function Probe() {
  const nav = useAppNav();
  return (
    <div>
      <span data-testid="rail">{String(nav.rail)}</span>
      <span data-testid="overlay-only">{String(nav.overlayOnly)}</span>
      <button onClick={nav.toggle}>toggle</button>
    </div>
  );
}

function Forcer() {
  useForceNavRail();
  return null;
}

function Harness({ writing = false, force = false }: { writing?: boolean; force?: boolean }) {
  const [open, setOpen] = useState(false);
  const nav = useAppNavState({ writing, overlayOpen: open, setOverlayOpen: setOpen });
  return (
    <AppNavProvider value={nav}>
      <Probe />
      {force ? <Forcer /> : null}
    </AppNavProvider>
  );
}

describe("isNavRail", () => {
  it("Schreibmodus ist nie eine Schiene", () => {
    expect(isNavRail({ writing: true, collapsed: true, narrow: true, forced: true })).toBe(false);
    expect(isNavRail({ writing: false, collapsed: false, narrow: false, forced: false })).toBe(false);
    expect(isNavRail({ writing: false, collapsed: false, narrow: true, forced: false })).toBe(true);
    expect(isNavRail({ writing: false, collapsed: false, narrow: false, forced: true })).toBe(true);
  });
});

describe("useAppNavState", () => {
  beforeEach(() => {
    window.localStorage.clear();
    delete document.documentElement.dataset.navRail;
    mockMatchMedia(false);
  });

  it("klappt breit per Knopf ein und merkt den Zustand", () => {
    render(<Harness />);
    expect(screen.getByTestId("rail").textContent).toBe("false");
    act(() => screen.getByText("toggle").click());
    expect(screen.getByTestId("rail").textContent).toBe("true");
    expect(window.localStorage.getItem(NAV_COLLAPSED_STORAGE_KEY)).toBe("1");
    expect(document.documentElement.dataset.navRail).toBe("1");
  });

  it("liest den gespeicherten Zustand", () => {
    window.localStorage.setItem(NAV_COLLAPSED_STORAGE_KEY, "1");
    render(<Harness />);
    expect(screen.getByTestId("rail").textContent).toBe("true");
  });

  it("funktioniert ohne Speicher", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("gesperrt"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("gesperrt"); });
    render(<Harness />);
    act(() => screen.getByText("toggle").click());
    expect(screen.getByTestId("rail").textContent).toBe("true");
    vi.restoreAllMocks();
  });

  it("ist schmal immer eine Schiene, ausklappen nur als Überlagerung", () => {
    mockMatchMedia(true);
    render(<Harness />);
    expect(screen.getByTestId("rail").textContent).toBe("true");
    expect(screen.getByTestId("overlay-only").textContent).toBe("true");
    act(() => screen.getByText("toggle").click());
    expect(window.localStorage.getItem(NAV_COLLAPSED_STORAGE_KEY)).toBeNull();
  });

  it("useForceNavRail erzwingt die Schiene und gibt sie wieder frei", () => {
    const view = render(<Harness force />);
    expect(screen.getByTestId("rail").textContent).toBe("true");
    view.rerender(<Harness />);
    expect(screen.getByTestId("rail").textContent).toBe("false");
  });

  it("Schreibmodus bleibt ohne Schiene", () => {
    mockMatchMedia(true);
    render(<Harness writing />);
    expect(screen.getByTestId("rail").textContent).toBe("false");
  });
});
