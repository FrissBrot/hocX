import fs from "node:fs";
import path from "node:path";

import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import { locales } from "@/i18n/locale-config.generated";
import { featureDescription, featureName } from "./feature-labels";
import { FEATURES } from "./features.generated";

function commonT(locale: string) {
  const common = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "messages", locale, "common.json"), "utf-8"));
  return createTranslator({ locale, messages: { common }, namespace: "common" });
}

describe("featureName/featureDescription", () => {
  it("Übersetzung hat Vorrang vor dem deutschen DB-Wert", () => {
    const t = commonT("en");
    const feature = { code: "abgabebox", name: "Abgabebox", description: "Öffentliche Upload-Seite" };
    expect(featureName(t, feature)).toBe("Submission box");
    expect(featureDescription(t, feature)).toBe("Public upload page for participant submissions");
  });

  it("fällt ohne Übersetzung auf Name und Beschreibung aus der DB zurück", () => {
    const t = commonT("fr");
    const feature = { code: "kuenftiges_modul", name: "Künftiges Modul", description: "Aus der Datenbank" };
    expect(featureName(t, feature)).toBe("Künftiges Modul");
    expect(featureDescription(t, feature)).toBe("Aus der Datenbank");
    expect(featureDescription(t, { ...feature, description: null })).toBeNull();
  });

  it("jedes Modul aus features.json hat Name und Beschreibung in jeder Sprache", () => {
    for (const locale of locales) {
      const t = commonT(locale);
      for (const feature of FEATURES) {
        expect(t.has(`features.${feature.code}`), `${locale}: features.${feature.code}`).toBe(true);
        expect(t.has(`featureDescriptions.${feature.code}`), `${locale}: featureDescriptions.${feature.code}`).toBe(true);
      }
    }
  });
});
