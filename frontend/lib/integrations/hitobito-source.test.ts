import fs from "node:fs";
import path from "node:path";

import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import { locales } from "@/i18n/locale-config.generated";

import { hitobitoSourceName, sourceNoticeParams } from "./hitobito-source";

// 1.12.1: Termine aus Anlässen einer weiteren hitobito-Instanz (Typ other) zeigten «Verwaltet über
// X (X)»: {source} ist dort schon der Verbindungsname (Backend instances.display_name), {name}
// wiederholte ihn. Der Name in Klammern erscheint nur noch, wenn er etwas anderes sagt.

function eventsTranslator(locale: string) {
  const file = path.join(__dirname, "..", "..", "messages", locale, "events.json");
  const messages = JSON.parse(fs.readFileSync(file, "utf-8")) as Record<string, unknown>;
  return createTranslator({ locale, messages: { events: messages }, namespace: "events" });
}

const fallback = (key: string) => (key === "instances.other" ? "Mitgliederdatenbank" : key.replace("instances.", "").toUpperCase());

describe("sourceNoticeParams", () => {
  it("lässt den Namen weg, wenn er {source} entspricht oder fehlt", () => {
    expect(sourceNoticeParams("Pfadi Muster", "Pfadi Muster")).toEqual({ source: "Pfadi Muster", name: "", withName: "no" });
    expect(sourceNoticeParams("Pfadi Muster", " pfadi muster ")).toMatchObject({ withName: "no" });
    expect(sourceNoticeParams("Mitgliederdatenbank", null)).toMatchObject({ withName: "no" });
    expect(sourceNoticeParams("MiData", "")).toMatchObject({ withName: "no" });
  });

  it("nennt einen abweichenden Verbindungsnamen (MiData, Verbindung «Vorstand»)", () => {
    expect(sourceNoticeParams("MiData", "Vorstand")).toEqual({ source: "MiData", name: "Vorstand", withName: "yes" });
  });

  it("passt zu hitobitoSourceName für Instanzen vom Typ other", () => {
    const source = hitobitoSourceName(fallback, "other", "Pfadi Muster");
    expect(sourceNoticeParams(source, "Pfadi Muster").withName).toBe("no");
  });
});

describe.each(locales)("events.hitobito-Hinweise (%s)", (locale) => {
  const t = eventsTranslator(locale);

  it.each(["hitobito.managedNotice", "hitobito.unlinkedNotice"])("%s: kein doppelter Name bei Typ other", (key) => {
    const text = t(key, sourceNoticeParams("Pfadi Muster", "Pfadi Muster"));
    expect(text).toContain("Pfadi Muster");
    expect(text).not.toContain("(Pfadi Muster)");
    expect(text).not.toMatch(/\(\s*\)/);
  });

  it.each(["hitobito.managedNotice", "hitobito.unlinkedNotice"])("%s: abweichender Verbindungsname in Klammern", (key) => {
    expect(t(key, sourceNoticeParams("MiData", "Vorstand"))).toContain("MiData (Vorstand)");
  });
});
