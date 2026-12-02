import type { FeatureCode } from "@/lib/features.generated";

// Bereiche der Produkt-Tour (components/website/website-tour.tsx), Landing Page v3: sechs Reiter mit
// je drei Punkten. Bewusst kein Client-Modul: die Seite (Server-Komponente) braucht die Listen, um je
// Reiter bzw. Punkt «enthalten ab» aus dem Preiskatalog zu berechnen - Werte aus einem
// «use client»-Modul kämen dort nur als Client-Referenz an.

export const TOUR_TABS = ["protocol", "todos", "photos", "submissions", "documents", "import"] as const;
export type TourTab = (typeof TOUR_TABS)[number];

export const TOUR_POINTS = ["point1", "point2", "point3"] as const;
export type TourPoint = (typeof TOUR_POINTS)[number];

/** Buchbares Feature je Reiter (Codes aus permissions/features.json); ohne Eintrag: Grundfunktion.
 *  Ist das Feature nicht buchbar, fällt der ganze Reiter weg. */
export const TOUR_FEATURES: Partial<Record<TourTab, FeatureCode>> = {
  submissions: "abgabebox",
};

/** Buchbares Feature einzelner Punkte: «enthalten ab» am Punkt, nicht buchbar = Punkt fällt weg.
 *  Die Echtheitsprüfung selbst ist Grundfunktion, nur das eigene Erscheinungsbild ist buchbar. */
export const TOUR_POINT_FEATURES: Partial<Record<TourTab, Partial<Record<TourPoint, FeatureCode>>>> = {
  todos: { point2: "task_packages", point3: "todo_fines" },
  photos: { point3: "photo_sharing" },
  documents: { point1: "document_designer" },
};

/** Alle Feature-Codes der Tour (Reiter und Punkte), für die Auswertung in page.tsx. */
export function tourFeatureCodes(): FeatureCode[] {
  const codes = new Set<FeatureCode>(Object.values(TOUR_FEATURES));
  for (const points of Object.values(TOUR_POINT_FEATURES)) for (const code of Object.values(points ?? {})) codes.add(code);
  return [...codes];
}
