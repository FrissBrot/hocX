// Name und Beschreibung buchbarer Module (permissions/features.json) in der UI-Sprache (1.7).
//
// Die Tabelle `feature` liefert Name und Beschreibung nur deutsch (Plattform-Admin › Preise kann sie
// ändern). Für die Abo-Seite hat die Übersetzung Vorrang: `common.features.<code>` bzw.
// `common.featureDescriptions.<code>`. Fehlt ein Schlüssel (z. B. ein neues Modul, dessen Übersetzung
// noch aussteht), bleibt der Wert aus der Datenbank als Rückfall.
//
// `t` ist ein Übersetzer für den Namespace «common» (CLAUDE.md i18n Regel 3: Hilfsfunktionen nehmen
// `t` als Parameter).

import type { useTranslations } from "next-intl";

type CommonT = ReturnType<typeof useTranslations>;

export type FeatureTextSource = { code: string; name: string; description?: string | null };

export function featureName(t: CommonT, feature: FeatureTextSource): string {
  const key = `features.${feature.code}`;
  return t.has(key) ? t(key) : feature.name;
}

export function featureDescription(t: CommonT, feature: FeatureTextSource): string | null {
  const key = `featureDescriptions.${feature.code}`;
  return t.has(key) ? t(key) : feature.description ?? null;
}
