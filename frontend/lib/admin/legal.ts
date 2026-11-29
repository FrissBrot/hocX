// Gemeinsame Werte für Plattform-Admin › Rechtliches (Server-Seite und Client-Komponenten). Liegt
// bewusst nicht in einer "use client"-Datei: Werte von dort kommen in Server Components nur als
// Client-Referenz an.
export type AdminDpaAcceptanceStatus = "all" | "current" | "outdated" | "none";
export const DPA_ACCEPTANCE_STATUSES: readonly AdminDpaAcceptanceStatus[] = ["all", "current", "outdated", "none"];
