"use client";

// Bussen ein-/ausschaltbar (1.15) - die eine zentrale Abfrage im Frontend (nur Benutzerführung; das
// Backend prüft jeden Weg selbst, backend/app/core/fines_switch.py).
//
// Das Backend blendet die Features `fines` und `todo_fines` aus den Features der Session aus, wenn die
// Organisation das Bussen-System ausgeschaltet hat (Einstellungen › Finanzen) oder es nicht im Abo
// ist. Darum genügt hier `featureAccess(session, "fines")`; das Recht `fines.manage` ist an `fines`
// gebunden und fällt in `can()` von selbst weg.
//
// - Server Components / Hilfsfunktionen mit Session: `finesEnabled(session)` aus lib/fines-access.ts
//   (ohne "use client"; eine Funktion aus diesem Modul wirft auf dem Server).
// - Client-Komponenten in der App-Shell: `useFinesEnabled()` (Wert aus der Session der Shell).
// - Pendenzen-Bussen (Zusatzmodul): `todoFinesEnabled(session)` (lib/fines-access.ts) / `useTodoFinesEnabled()`.

import { createContext, type ReactNode, useContext } from "react";

import { finesEnabled, todoFinesEnabled, type FeatureSession } from "@/lib/fines-access";

type FinesState = { fines: boolean; todoFines: boolean };

// Ohne Provider (Einzeltests von Komponenten) bleibt alles sichtbar wie vor 1.15; in der App setzt
// die App-Shell den Wert immer aus der Session.
const FinesContext = createContext<FinesState>({ fines: true, todoFines: true });

export function FinesProvider({ session, children }: { session: FeatureSession; children: ReactNode }) {
  const fines = finesEnabled(session);
  const todoFines = todoFinesEnabled(session);
  return <FinesContext.Provider value={{ fines, todoFines }}>{children}</FinesContext.Provider>;
}

/** Bussen-System sichtbar? Alles mit Bussen (Blöcke, Listen, Widgets, Felder) prüft diesen Hook. */
export function useFinesEnabled(): boolean {
  return useContext(FinesContext).fines;
}

/** Pendenzen-Bussen sichtbar? */
export function useTodoFinesEnabled(): boolean {
  return useContext(FinesContext).todoFines;
}
