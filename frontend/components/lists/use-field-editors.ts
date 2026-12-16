"use client";

// Editoren der Feldtypen Zahl, Datum, Auswahl und Ja/Nein (1.17, L2) erst laden, wenn eine Liste
// solche Spalten hat: hält sie (samt DateInput) aus dem Start-Bundle der Listen- und
// Protokollseite. Bis sie geladen sind, zeigen die Aufrufer den Wert als Text.
import { useEffect, useState } from "react";

type FieldEditorsModule = typeof import("@/components/lists/list-field-editors");

export function useFieldEditors(needed: boolean): FieldEditorsModule | null {
  const [loaded, setLoaded] = useState<FieldEditorsModule | null>(null);
  useEffect(() => {
    if (!needed || loaded) return;
    let active = true;
    void import("@/components/lists/list-field-editors").then((module) => {
      if (active) setLoaded(module);
    });
    return () => {
      active = false;
    };
  }, [needed, loaded]);
  return loaded;
}
