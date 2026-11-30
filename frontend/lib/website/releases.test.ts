import { describe, expect, it } from "vitest";

import { locales } from "@/i18n/locale-config.generated";

import { featureVersionLabel, latestNews, localized, WEBSITE_RELEASES, type WebsiteRelease } from "./releases";

const release = (version: string, items: number): WebsiteRelease => ({
  version,
  date: "2026-01-01",
  title: { de: `Titel ${version}` },
  items: Array.from({ length: items }, (_, index) => ({ feature: null, title: { de: `${version}-${index}` }, text: { de: "Text", en: "Text en" } })),
});

describe("website releases", () => {
  it("nimmt die UI-Sprache, sonst die Standardsprache", () => {
    expect(localized({ de: "Hallo", en: "Hello" }, "en")).toBe("Hello");
    expect(localized({ de: "Hallo" }, "fr")).toBe("Hallo");
    expect(localized({ de: "Hallo" }, "xx")).toBe("Hallo");
  });

  it("nennt Feature-Versionen ohne Patch-Stelle", () => {
    expect(featureVersionLabel("1.7.0")).toBe("1.7");
    expect(featureVersionLabel("1.10.0")).toBe("1.10");
  });

  it("liefert die neusten Punkte über Versionen hinweg", () => {
    const news = latestNews([release("1.8.0", 2), release("1.7.0", 5)], 4);
    expect(news.map((entry) => entry.title.de)).toEqual(["1.8.0-0", "1.8.0-1", "1.7.0-0", "1.7.0-1"]);
    expect(news[2].version).toBe("1.7.0");
  });

  it("enthält nur Feature-Versionen mit Texten in allen Sprachen (erzeugt aus website/content)", () => {
    expect(WEBSITE_RELEASES.length).toBeGreaterThan(0);
    for (const entry of WEBSITE_RELEASES) {
      expect(entry.version).toMatch(/^\d+\.\d+\.0$/);
      for (const locale of locales) {
        expect(entry.title[locale]).toBeTruthy();
        for (const item of entry.items) {
          expect(item.title[locale]).toBeTruthy();
          expect(item.text[locale]).toBeTruthy();
        }
      }
    }
    // Neuste Version zuerst
    const versions = WEBSITE_RELEASES.map((entry) => entry.version.split(".").map(Number));
    for (let index = 1; index < versions.length; index++) {
      const [a, b] = [versions[index - 1], versions[index]];
      expect(a[0] * 1000 + a[1]).toBeGreaterThan(b[0] * 1000 + b[1]);
    }
  });
});
