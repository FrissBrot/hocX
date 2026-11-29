import type { PublicPlanComparison } from "@/types/api";

// Feste Angaben der Website, die (noch) keine Quelle in Datenbank oder Katalog haben. Die Testphase
// steht verbindlich in den Nutzungsbedingungen (messages/<locale>/legal.json, terms.sections.pricing);
// hier nur als Zahl für die Website-Texte ({days}). Ändern = beide Stellen anpassen.
export const TRIAL_DAYS = 30;

export type FeatureAvailability = { kind: "all" } | { kind: "plan"; plan: string } | { kind: "addon" } | { kind: "unavailable" };

/** Wo ein Feature laut Preiskatalog (DB) enthalten ist: in jedem buchbaren Abo, ab dem günstigsten
 *  Abo, das es enthält (Abos kommen günstigstes zuerst), nur einzeln zubuchbar oder gar nicht
 *  buchbar. Ohne Katalog (Backend nicht erreichbar) «all», damit nichts Falsches dasteht. */
export function featureAvailability(feature: string, comparison: PublicPlanComparison): FeatureAvailability {
  const { plans } = comparison;
  if (plans.length === 0) return { kind: "all" };
  const including = plans.filter((plan) => plan.features.some((own) => own.code === feature));
  if (including.length === plans.length) return { kind: "all" };
  if (including.length > 0) return { kind: "plan", plan: including[0].name };
  const standalone = comparison.features.some((own) => own.code === feature && own.standalone_price_monthly_rp !== null);
  return standalone ? { kind: "addon" } : { kind: "unavailable" };
}

/** «Deutsch, Englisch, Französisch und Italienisch» in der UI-Sprache, aus der Locale-Liste. */
export function languageSentence(codes: readonly string[], intlLocale: string): string {
  const names = new Intl.DisplayNames([intlLocale], { type: "language" });
  return new Intl.ListFormat(intlLocale, { style: "long", type: "conjunction" }).format(codes.map((code) => names.of(code) ?? code));
}
