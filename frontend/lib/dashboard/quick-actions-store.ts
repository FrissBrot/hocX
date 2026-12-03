"use client";

// Schnellaktionen der Übersicht für die untere Navigation auf dem Smartphone (Dashboard 1.12, Doc
// «Smartphone»: keine zweite Leiste, sondern ein «+» in der bestehenden Navigation). Die Übersicht
// meldet ihre Aktionen hier an, die Tableiste (mobile-shell.tsx) zeigt sie, solange die
// Übersicht offen ist.

import { useEffect, useSyncExternalStore } from "react";

export type QuickActionEntry = { key: string; label: string; onSelect: () => void };

let actions: QuickActionEntry[] = [];
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

export function setDashboardQuickActions(next: QuickActionEntry[]) {
  actions = next;
  emit();
}

export function useDashboardQuickActions(): QuickActionEntry[] {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => actions,
    () => actions,
  );
}

/** Für die Übersicht: Aktionen anmelden und beim Verlassen wieder entfernen. */
export function useRegisterDashboardQuickActions(entries: QuickActionEntry[]) {
  useEffect(() => {
    setDashboardQuickActions(entries);
    return () => setDashboardQuickActions([]);
  }, [entries]);
}
