import { render } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { describe, expect, it } from "vitest";

import { defaultLocale, htmlLangFor, localeConfig, locales } from "@/i18n/locale-config.generated";
import { applyHtmlLang, HtmlLangSync } from "./html-lang-sync";

describe("html lang (Rechtschreibprüfung in UI-Sprache)", () => {
  it("bildet jede Locale auf ihr htmlLang aus i18n/locales.json ab, Unbekanntes auf die Standardsprache", () => {
    for (const code of locales) expect(htmlLangFor(code)).toBe(localeConfig[code].htmlLang);
    expect(htmlLangFor("de")).toBe("de-CH");
    expect(htmlLangFor("xx")).toBe(localeConfig[defaultLocale].htmlLang);
    expect(htmlLangFor(null)).toBe(localeConfig[defaultLocale].htmlLang);
  });

  it("setzt document.documentElement.lang beim Rendern und beim Sprachwechsel", () => {
    document.documentElement.lang = "de";
    render(
      <NextIntlClientProvider locale="de" messages={{}}>
        <HtmlLangSync />
      </NextIntlClientProvider>,
    );
    expect(document.documentElement.lang).toBe("de-CH");
    // Sprachwahl (Profil, Website) ruft applyHtmlLang direkt vor router.refresh()
    applyHtmlLang("en");
    expect(document.documentElement.lang).toBe(htmlLangFor("en"));
    applyHtmlLang("it");
    expect(document.documentElement.lang).toBe("it-CH");
  });
});
