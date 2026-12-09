"use client";

// Ein-/Ausklappzustand der beiden Studio-Leisten (Document Studio P1, 1.14). Entscheid 9.12.2026: pro
// Person und für alle Vorlagen gleich. Eine Personen-Einstellung im Backend gibt es dafür (noch) nicht,
// darum wie der gemerkte Bearbeitungsmodus und die App-Navigation im Browser (localStorage). Ohne
// gespeicherten Wert startet ein schmales Fenster (Laptop, ≤ 1300 px) im «Fokus» (beide eingeklappt).

import { useCallback, useLayoutEffect, useState } from "react";

export const STUDIO_PANELS_STORAGE_KEY = "hocx.documentStudio.panels";
/** Laptop-Breite des Designs: hier startet das Studio ohne gespeicherten Zustand im Fokus. */
export const STUDIO_COMPACT_QUERY = "(max-width: 1300px)";

export type StudioPanels = { left: boolean; right: boolean };

const OPEN: StudioPanels = { left: true, right: true };
const FOCUS: StudioPanels = { left: false, right: false };

export function readStudioPanels(): StudioPanels | null {
  try {
    const raw = window.localStorage.getItem(STUDIO_PANELS_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<StudioPanels> | null;
    if (!parsed || typeof parsed.left !== "boolean" || typeof parsed.right !== "boolean") return null;
    return { left: parsed.left, right: parsed.right };
  } catch {
    return null;
  }
}

export function writeStudioPanels(panels: StudioPanels): void {
  try {
    window.localStorage.setItem(STUDIO_PANELS_STORAGE_KEY, JSON.stringify(panels));
  } catch {
    // Speicher gesperrt (privates Fenster, Richtlinie): Zustand gilt nur für diese Sitzung.
  }
}

/** Startzustand: gespeichert, sonst Fokus am Laptop und beide offen auf grossen Bildschirmen. */
export function initialStudioPanels(): StudioPanels {
  const stored = readStudioPanels();
  if (stored) return stored;
  try {
    return window.matchMedia(STUDIO_COMPACT_QUERY).matches ? FOCUS : OPEN;
  } catch {
    return OPEN;
  }
}

export type StudioPanelsState = StudioPanels & {
  /** Beide Leisten eingeklappt. */
  focus: boolean;
  setLeft: (open: boolean) => void;
  setRight: (open: boolean) => void;
  toggleLeft: () => void;
  toggleRight: () => void;
};

export function useStudioPanels(): StudioPanelsState {
  const [panels, setPanels] = useState<StudioPanels>(OPEN);
  // Vor dem ersten Paint korrigieren (der Designer lädt ohnehin erst im Browser)
  useLayoutEffect(() => setPanels(initialStudioPanels()), []);
  const update = useCallback((patch: Partial<StudioPanels>) => {
    setPanels((current) => {
      const next = { ...current, ...patch };
      writeStudioPanels(next);
      return next;
    });
  }, []);
  const setLeft = useCallback((left: boolean) => update({ left }), [update]);
  const setRight = useCallback((right: boolean) => update({ right }), [update]);
  const toggleLeft = useCallback(() => setPanels((current) => {
    const next = { ...current, left: !current.left };
    writeStudioPanels(next);
    return next;
  }), []);
  const toggleRight = useCallback(() => setPanels((current) => {
    const next = { ...current, right: !current.right };
    writeStudioPanels(next);
    return next;
  }), []);
  return { ...panels, focus: !panels.left && !panels.right, setLeft, setRight, toggleLeft, toggleRight };
}
