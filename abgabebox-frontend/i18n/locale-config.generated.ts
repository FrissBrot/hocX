// GENERATED FILE - do not edit by hand. Source of truth: i18n/locales.json (repo root).
// Regenerate with: python3 scripts/sync-i18n-config.py

export type Locale = "de" | "en" | "fr" | "it";

export interface LocaleInfo {
  /** Anzeigename in der aktuellen UI-Sprache (z.B. fuer Listen im Platform-Admin). */
  label: string;
  /** Name der Sprache in sich selbst, fuer den Language Selector ("Français", "Italiano"). */
  nativeLabel: string;
  /** Sprach-Tag fuer <html lang> (Rechtschreibpruefung, Silbentrennung), z.B. "de-CH"; optional
   * "htmlLang" in i18n/locales.json, sonst der Locale-Code. */
  htmlLang: string;
}

export const defaultLocale: Locale = "de";

export const localeCookieName = "hocx_locale";

export const locales: readonly Locale[] = ["de", "en", "fr", "it"] as const;

export const localeConfig: Record<Locale, LocaleInfo> = {
  "de": { label: "Deutsch", nativeLabel: "Deutsch", htmlLang: "de-CH" },
  "en": { label: "Englisch", nativeLabel: "English", htmlLang: "en" },
  "fr": { label: "Franz\u00f6sisch", nativeLabel: "Fran\u00e7ais", htmlLang: "fr-CH" },
  "it": { label: "Italienisch", nativeLabel: "Italiano", htmlLang: "it-CH" }
};

export function isLocale(value: string | undefined | null): value is Locale {
  return !!value && (locales as readonly string[]).includes(value);
}

/** Wert fuer <html lang> zur UI-Sprache (Schweizer Varianten, siehe i18n/locales.json). */
export function htmlLangFor(value: string | undefined | null): string {
  return localeConfig[isLocale(value) ? value : defaultLocale].htmlLang;
}
