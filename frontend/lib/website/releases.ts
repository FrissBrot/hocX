import { defaultLocale, isLocale, type Locale } from "@/i18n/locale-config.generated";

import generated from "./releases.generated.json";

// Neue Funktionen je Feature-Version (x.y.0) für die Website: kundenverständliche Zusammenfassung in
// allen Sprachen aus website/content/<version>.json, Datum aus dem CHANGELOG. Erzeugt und geprüft von
// scripts/sync-website-content.py (nur veröffentlichte Versionen ohne «draft»), RUNBOOK «Release».

export type LocalizedText = Partial<Record<Locale, string>>;

export type WebsiteReleaseItem = { feature: string | null; title: LocalizedText; text: LocalizedText };

export type WebsiteRelease = { version: string; date: string | null; title: LocalizedText; items: WebsiteReleaseItem[] };

export const WEBSITE_RELEASES: readonly WebsiteRelease[] = generated.releases as WebsiteRelease[];

/** Text in der UI-Sprache, sonst in der Standardsprache (der Check verlangt alle Sprachen). */
export function localized(text: LocalizedText, locale: string): string {
  return (isLocale(locale) ? text[locale] : undefined) ?? text[defaultLocale] ?? "";
}

/** «1.7.0» → «1.7» (Feature-Versionen werden ohne Patch-Stelle genannt). */
export function featureVersionLabel(version: string): string {
  return version.replace(/\.0$/, "");
}

export type NewsEntry = WebsiteReleaseItem & { version: string; date: string | null };

/** Die neusten Punkte über die letzten Versionen hinweg (neuste Version zuerst). */
export function latestNews(releases: readonly WebsiteRelease[], limit: number): NewsEntry[] {
  return releases.flatMap((release) => release.items.map((item) => ({ ...item, version: release.version, date: release.date }))).slice(0, limit);
}
