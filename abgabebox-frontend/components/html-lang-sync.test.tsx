import { describe, expect, it } from "vitest";

import { defaultLocale, htmlLangFor, localeConfig, locales } from "@/i18n/locale-config.generated";
import { applyHtmlLang } from "./html-lang-sync";

describe("html lang (Rechtschreibprüfung in UI-Sprache)", () => {
  it("bildet jede Locale auf ihr htmlLang aus i18n/locales.json ab, Unbekanntes auf die Standardsprache", () => {
    for (const code of locales) expect(htmlLangFor(code)).toBe(localeConfig[code].htmlLang);
    expect(htmlLangFor("de")).toBe("de-CH");
    expect(htmlLangFor("xx")).toBe(localeConfig[defaultLocale].htmlLang);
  });

  it("applyHtmlLang ist ausserhalb des Browsers ein No-op", () => {
    expect(() => applyHtmlLang("fr")).not.toThrow();
  });
});
