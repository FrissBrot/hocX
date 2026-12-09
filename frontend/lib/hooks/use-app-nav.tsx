"use client";

/**
 * Einklappbare App-Navigation (1.14): Symbolschiene statt voller Seitenleiste.
 *
 * - Zustand «eingeklappt» pro Gerät/Browser in localStorage (nur Komfort, kein Backend; ohne Speicher
 *   bleibt die Navigation ausgeklappt).
 * - Unter 1280 px Breite ist die Navigation immer eine Schiene, ausklappen = Überlagerung über dem Inhalt.
 * - Seiten, die viel Platz brauchen (Document Studio), erzwingen die Schiene mit `useForceNavRail()`;
 *   dort klappt die Navigation ebenfalls nur als Überlagerung aus.
 * - Der Protokoll-Schreibmodus bleibt wie bisher (Navigation ausgeblendet, Überlagerung am Rand).
 *
 * Das Layout selbst hängt an `html[data-nav-rail="1"]` (CSS in globals.css). Das Attribut setzt vor dem
 * ersten Paint ein Inline-Skript im Root-Layout und danach dieser Hook, damit beim Laden nichts springt.
 */

import { createContext, ReactNode, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useState } from "react";

export const NAV_COLLAPSED_STORAGE_KEY = "hocx-nav-collapsed";
/** Unter dieser Breite ist die Navigation immer eine Schiene (Spiegel in layout.tsx und globals.css). */
export const NAV_NARROW_QUERY = "(max-width: 1279px)";

export function readNavCollapsed(): boolean {
  try {
    return window.localStorage.getItem(NAV_COLLAPSED_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

export function writeNavCollapsed(collapsed: boolean): void {
  try {
    if (collapsed) window.localStorage.setItem(NAV_COLLAPSED_STORAGE_KEY, "1");
    else window.localStorage.removeItem(NAV_COLLAPSED_STORAGE_KEY);
  } catch {
    // Speicher gesperrt (privates Fenster, Richtlinie): Zustand gilt nur für diese Sitzung.
  }
}

/** Ob die Navigation als Schiene dargestellt wird. Schreibmodus ist ausgenommen (eigene Überlagerung). */
export function isNavRail(input: { writing: boolean; collapsed: boolean; narrow: boolean; forced: boolean }): boolean {
  return !input.writing && (input.collapsed || input.narrow || input.forced);
}

export type AppNav = {
  /** Navigation wird gerade als Symbolschiene dargestellt. */
  rail: boolean;
  /** Von der Person eingeklappt (gespeichert). */
  collapsed: boolean;
  /** Schmales Fenster (< 1280 px): Schiene ist Pflicht. */
  narrow: boolean;
  /** Eine Seite erzwingt die Schiene (Document Studio). */
  forceRail: boolean;
  /** Ausklappen geht nur als Überlagerung (schmal oder erzwungen). */
  overlayOnly: boolean;
  /** Überlagerung mit der vollen Navigation ist offen. */
  overlayOpen: boolean;
  openOverlay: () => void;
  closeOverlay: () => void;
  /** Wechselt zwischen Schiene und voller Navigation (Überlagerung oder gespeicherter Zustand). */
  toggle: () => void;
  /** Meldet eine erzwungene Schiene an; die zurückgegebene Funktion nimmt sie wieder zurück. */
  requestForceRail: () => () => void;
};

const NOOP = () => undefined;
const DEFAULT_NAV: AppNav = {
  rail: false,
  collapsed: false,
  narrow: false,
  forceRail: false,
  overlayOnly: false,
  overlayOpen: false,
  openOverlay: NOOP,
  closeOverlay: NOOP,
  toggle: NOOP,
  requestForceRail: () => NOOP,
};

const AppNavContext = createContext<AppNav>(DEFAULT_NAV);

/** Zustand der App-Navigation für die AppShell (Besitzer). `overlay` ist der bestehende Auf/Zu-Zustand der Leiste. */
export function useAppNavState(input: { writing: boolean; overlayOpen: boolean; setOverlayOpen: (open: boolean) => void }): AppNav {
  const { writing, overlayOpen, setOverlayOpen } = input;
  const [collapsed, setCollapsed] = useState(false);
  const [narrow, setNarrow] = useState(false);
  const [forceCount, setForceCount] = useState(0);
  const [ready, setReady] = useState(false);

  // Erste Korrektur vor dem Paint (Server rendert ausgeklappt, ohne Storage/Breite zu kennen).
  useLayoutEffect(() => {
    setCollapsed(readNavCollapsed());
    const media = window.matchMedia(NAV_NARROW_QUERY);
    setNarrow(media.matches);
    setReady(true);
    const onChange = (event: MediaQueryListEvent) => setNarrow(event.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  const forced = forceCount > 0;
  const rail = isNavRail({ writing, collapsed, narrow, forced });
  const overlayOnly = narrow || forced;

  useLayoutEffect(() => {
    if (ready) document.documentElement.dataset.navRail = rail ? "1" : "0";
  }, [ready, rail]);

  // Keine Überlagerung ohne Schiene (z. B. Fenster aufgezogen).
  useEffect(() => {
    if (ready && !writing && !rail && overlayOpen) setOverlayOpen(false);
  }, [ready, writing, rail, overlayOpen, setOverlayOpen]);

  const openOverlay = useCallback(() => setOverlayOpen(true), [setOverlayOpen]);
  const closeOverlay = useCallback(() => setOverlayOpen(false), [setOverlayOpen]);
  const toggle = useCallback(() => {
    if (writing || overlayOnly) {
      setOverlayOpen(!overlayOpen);
      return;
    }
    const next = !collapsed;
    setCollapsed(next);
    writeNavCollapsed(next);
  }, [writing, overlayOnly, overlayOpen, collapsed, setOverlayOpen]);
  const requestForceRail = useCallback(() => {
    setForceCount((count) => count + 1);
    let released = false;
    return () => {
      if (released) return;
      released = true;
      setForceCount((count) => Math.max(0, count - 1));
    };
  }, []);

  return useMemo(
    () => ({ rail, collapsed, narrow, forceRail: forced, overlayOnly, overlayOpen, openOverlay, closeOverlay, toggle, requestForceRail }),
    [rail, collapsed, narrow, forced, overlayOnly, overlayOpen, openOverlay, closeOverlay, toggle, requestForceRail],
  );
}

export function AppNavProvider({ value, children }: { value: AppNav; children: ReactNode }) {
  return <AppNavContext.Provider value={value}>{children}</AppNavContext.Provider>;
}

/** Zustand der App-Navigation lesen und steuern. Ausserhalb der AppShell: neutrale Werte ohne Wirkung. */
export function useAppNav(): AppNav {
  return useContext(AppNavContext);
}

/**
 * Erzwingt die Symbolschiene, solange die Komponente eingehängt ist und `active` gilt
 * (Document Studio: Navigation nur als Überlagerung ausklappbar).
 */
export function useForceNavRail(active = true): void {
  const { requestForceRail } = useAppNav();
  useLayoutEffect(() => (active ? requestForceRail() : undefined), [active, requestForceRail]);
}
