import type { FeatureCode } from "@/lib/features.generated";

// Bereiche der Produkt-Tour (components/website/website-tour.tsx). Die Abgabebox hat seit 1.9.1 einen
// eigenen Abschnitt (components/website/website-submissions.tsx) statt eines Reiters. Bewusst kein Client-Modul: die
// Seite (Server-Komponente) braucht die Liste, um je Bereich «enthalten ab» aus dem Katalog zu
// berechnen - Werte aus einem «use client»-Modul kämen dort nur als Client-Referenz an.

export const TOUR_TABS = ["protocol", "todos", "photos", "documents", "import"] as const;
export type TourTab = (typeof TOUR_TABS)[number];

/** Buchbares Feature je Reiter (Codes aus permissions/features.json); ohne Eintrag: Grundfunktion. */
export const TOUR_FEATURES: Partial<Record<TourTab, FeatureCode>> = {
  documents: "document_designer",
};
