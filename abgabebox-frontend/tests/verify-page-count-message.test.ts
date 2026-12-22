// Prüfseite, veränderte Datei mit anderer Seitenzahl: «Das Original hat 1 Seiten» war in allen
// Sprachen ohne Plural formuliert (ein einseitiges Original ist der Normalfall bei Quittungen).
import fs from "node:fs";
import path from "node:path";
import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import { locales } from "@/i18n/locale-config.generated";

function messagesFor(locale: string) {
  const file = path.join(__dirname, "..", "messages", locale, "abgabebox.json");
  return { abgabebox: JSON.parse(fs.readFileSync(file, "utf-8")) };
}

describe.each(locales)("verify.modified.pageCount (%s)", (locale) => {
  const t = createTranslator({ locale, messages: messagesFor(locale), namespace: "abgabebox.verify" as never }) as unknown as (
    key: string,
    values?: Record<string, string | number>
  ) => string;

  it("sagt nie «1 Seiten»", () => {
    const one = t("modified.pageCount", { original: 1, uploaded: 2 });
    expect(one).not.toMatch(/\b1 (Seiten|pages|pagine)\b/);
    expect(t("modified.pageCount", { original: 3, uploaded: 1 })).not.toMatch(/\b1 (Seiten|pages|pagine)\b/);
  });
});
