"use client";

import { useEffect } from "react";
import { useLocale } from "next-intl";

import { htmlLangFor } from "@/i18n/locale-config.generated";

/** Setzt <html lang> auf die Schweizer Variante der UI-Sprache (de-CH, fr-CH, it-CH, en;
 * Quelle i18n/locales.json «htmlLang»), damit Rechtschreibprüfung und Silbentrennung des Browsers
 * die UI-Sprache nutzen. Der Server setzt den Wert schon im Root-Layout; dieser Baustein zieht ihn
 * nach einem Sprachwechsel ohne Neuladen (router.refresh) nach. Eingabefelder und Editoren erben
 * den Wert; eigene lang-Attribute (Document-Studio-Canvas mit Dokumentsprache, Sprachnamen in der
 * Sprachwahl) bleiben unberührt. */
export function applyHtmlLang(locale: string | null | undefined): void {
  if (typeof document === "undefined") return;
  const lang = htmlLangFor(locale);
  if (document.documentElement.lang !== lang) document.documentElement.lang = lang;
}

export function HtmlLangSync() {
  const locale = useLocale();
  useEffect(() => {
    applyHtmlLang(locale);
  }, [locale]);
  return null;
}
