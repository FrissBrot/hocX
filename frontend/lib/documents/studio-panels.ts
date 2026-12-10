"use client";

// Ein-/Ausklappzustand der beiden Studio-Leisten (Document Studio, 1.14). Entscheid 9./10.12.2026: pro
// Person und für alle Vorlagen gleich, auf jedem Gerät. Gespeichert als persönliche UI-Einstellung im
// Backend (lib/ui-preferences.ts, Schlüssel «document_studio.panels»); localStorage bleibt Sofortwert
// beim Öffnen und Rückfall ohne Verbindung. Beim Laden gleicht der Hook beide ab: der Wert des
// Backends gewinnt, ausser die Person hat schon umgeschaltet; fehlt er dort, wird der lokale Wert
// (z. B. aus P1) übernommen. Ohne gespeicherten Wert startet ein schmales Fenster (Laptop, ≤ 1300 px)
// im «Fokus» (beide eingeklappt).

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { loadUiPreference, saveUiPreference } from "@/lib/ui-preferences";

export const STUDIO_PANELS_STORAGE_KEY = "hocx.documentStudio.panels";
/** Laptop-Breite des Designs: hier startet das Studio ohne gespeicherten Zustand im Fokus. */
export const STUDIO_COMPACT_QUERY = "(max-width: 1300px)";

export type StudioPanels = { left: boolean; right: boolean };

const OPEN: StudioPanels = { left: true, right: true };
const FOCUS: StudioPanels = { left: false, right: false };

const PREFERENCE_KEY = "document_studio.panels";
// Schnelles Hin- und Herschalten ergibt nur eine Anfrage
const SAVE_DELAY_MS = 600;

/** Prüft einen gespeicherten Wert (lokal oder Backend); alles andere als zwei Wahrheitswerte = null. */
export function parseStudioPanels(value: unknown): StudioPanels | null {
  const parsed = value as Partial<StudioPanels> | null;
  if (!parsed || typeof parsed !== "object" || typeof parsed.left !== "boolean" || typeof parsed.right !== "boolean") return null;
  return { left: parsed.left, right: parsed.right };
}

export function readStudioPanels(): StudioPanels | null {
  try {
    const raw = window.localStorage.getItem(STUDIO_PANELS_STORAGE_KEY);
    if (!raw) return null;
    return parseStudioPanels(JSON.parse(raw));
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
  // Hat die Person schon umgeschaltet, bevor das Backend antwortete, gilt ihr Zustand
  const touched = useRef(false);
  const saveTimer = useRef<number | null>(null);
  const unsaved = useRef<StudioPanels | null>(null);
  const flush = useCallback((keepalive = false) => {
    if (saveTimer.current !== null) window.clearTimeout(saveTimer.current);
    saveTimer.current = null;
    const next = unsaved.current;
    unsaved.current = null;
    // Ohne Verbindung bleibt der lokale Wert; beim nächsten Umschalten erneut
    if (next) saveUiPreference(PREFERENCE_KEY, next, { keepalive }).catch(() => undefined);
  }, []);
  const saveRemote = useCallback(
    (next: StudioPanels) => {
      unsaved.current = next;
      if (saveTimer.current !== null) window.clearTimeout(saveTimer.current);
      saveTimer.current = window.setTimeout(() => flush(), SAVE_DELAY_MS);
    },
    [flush]
  );
  // Vor dem ersten Paint den lokalen Sofortwert setzen (der Designer lädt ohnehin erst im Browser)
  useLayoutEffect(() => setPanels(initialStudioPanels()), []);
  // Danach mit der persönlichen Einstellung im Backend abgleichen
  useEffect(() => {
    let active = true;
    loadUiPreference(PREFERENCE_KEY)
      .then((value) => {
        if (!active || touched.current) return;
        const remote = parseStudioPanels(value);
        if (remote) {
          writeStudioPanels(remote);
          setPanels(remote);
          return;
        }
        // Noch nichts im Backend: einen lokal gemerkten Zustand (P1) einmal übernehmen
        const local = readStudioPanels();
        if (local) saveRemote(local);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [saveRemote]);
  // Studio bzw. Seite verlassen (auch Neuladen): noch nicht gesendeten Zustand sofort speichern
  useEffect(() => {
    const onHide = () => flush(true);
    window.addEventListener("pagehide", onHide);
    return () => {
      window.removeEventListener("pagehide", onHide);
      flush();
    };
  }, [flush]);
  const change = useCallback(
    (apply: (current: StudioPanels) => StudioPanels) => {
      touched.current = true;
      setPanels((current) => {
        const next = apply(current);
        if (next.left === current.left && next.right === current.right) return current;
        writeStudioPanels(next);
        saveRemote(next);
        return next;
      });
    },
    [saveRemote]
  );
  const setLeft = useCallback((left: boolean) => change((current) => ({ ...current, left })), [change]);
  const setRight = useCallback((right: boolean) => change((current) => ({ ...current, right })), [change]);
  const toggleLeft = useCallback(() => change((current) => ({ ...current, left: !current.left })), [change]);
  const toggleRight = useCallback(() => change((current) => ({ ...current, right: !current.right })), [change]);
  return { ...panels, focus: !panels.left && !panels.right, setLeft, setRight, toggleLeft, toggleRight };
}
