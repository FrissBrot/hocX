import fs from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { loadMessages } from "@/i18n/load-messages";
import { locales } from "@/i18n/locale-config.generated";
import { SYSTEM_ROLE_PERMISSIONS, type SystemRoleKey } from "@/lib/permissions.generated";
import type { SessionInfo } from "@/types/api";

import { rankEntries } from "./match";
import { translatorFor } from "./multilingual";
import { SETTING_DEFS, SETTING_SECTIONS } from "./setting-entries";
import { buildStaticEntries } from "./static-entries";

const ROOT = path.resolve(__dirname, "../..");
const MESSAGES = path.join(ROOT, "messages");

function sourceFiles(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === "node_modules" || entry.name.startsWith(".") ? [] : sourceFiles(full);
    return /\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name) ? [full] : [];
  });
}

const SOURCES = [...sourceFiles(path.join(ROOT, "components")), ...sourceFiles(path.join(ROOT, "app"))].map((file) => fs.readFileSync(file, "utf8"));
const ALL_SOURCE = SOURCES.join("\n");
// Sprungmarke als Literal (data-search-anchor="x") oder als String in einer Datei, die
// data-search-anchor setzt (Felder aus einer Liste, z. B. Kontakt- und Rechnungsangaben)
const ANCHOR_SOURCE = SOURCES.filter((source) => /data-search-anchor|searchAnchor=|<ProfileSection|<PrivacyCard/.test(source)).join("\n");

function lookup(messages: Record<string, unknown>, key: string): string | undefined {
  let node: unknown = messages;
  for (const part of key.split(".")) {
    if (!node || typeof node !== "object") return undefined;
    node = (node as Record<string, unknown>)[part];
  }
  return typeof node === "string" ? node : undefined;
}

function sessionFor(role: SystemRoleKey, features = ["finance", "fines", "invoicing", "accounting", "assistant", "custom_domain", "verify_domain", "claude_access"]): SessionInfo {
  return {
    authenticated: true,
    user: { id: "u1", display_name: "A B" },
    current_tenant: { id: "t1", name: "Organisation", enabled_features: features },
    permissions: [...SYSTEM_ROLE_PERMISSIONS[role]],
    roles: [{ id: `r-${role}`, name: null, system_key: role }],
  } as unknown as SessionInfo;
}

const catalogs = Object.fromEntries(locales.map((locale) => [locale, loadMessages(MESSAGES, locale)]));
const tNav = translatorFor(catalogs.de.nav as Record<string, unknown>);
const tSearch = translatorFor(catalogs.de.search as Record<string, unknown>);

describe("Einstellungs-Anker (Ctrl+K)", () => {
  it("jeder Eintrag hat eine eindeutige Kennung und eine Sprungmarke im Code (kein toter Link)", () => {
    const ids = SETTING_DEFS.map((def) => def.id);
    expect(new Set(ids).size).toBe(ids.length);
    const missing = SETTING_DEFS.filter((def) => def.anchor && !ANCHOR_SOURCE.includes(`"${def.anchor}"`));
    const anchorless = SETTING_DEFS.filter((def) => !def.anchor && !def.href.includes("?tab="));
    expect(anchorless.map((def) => def.id)).toEqual([]);
    expect(missing.map((def) => `${def.id} → data-search-anchor="${def.anchor}"`)).toEqual([]);
    // Öffner: eigener Knopf (data-search-opener) oder ein Reiter mit dieser Kennung (Tabs / Datenschutz)
    const TAB_SOURCE = SOURCES.filter((source) => /role="tab"|<Tabs/.test(source)).join("\n");
    const openers = SETTING_DEFS.filter((def) => def.opener && !ALL_SOURCE.includes(`data-search-opener="${def.opener}"`) && !TAB_SOURCE.includes(`"${def.opener}"`));
    expect(openers.map((def) => `${def.id} → data-search-opener="${def.opener}"`)).toEqual([]);
    const sections = SETTING_DEFS.filter((def) => def.section && !SETTING_DEFS.some((other) => other.id === def.section) && !SETTING_SECTIONS[def.section]);
    expect(sections.map((def) => def.id)).toEqual([]);
  });

  it("Titel sind wortgleich mit der Beschriftung auf der Seite, in allen Sprachen", () => {
    const problems: string[] = [];
    for (const locale of locales) {
      const catalog = catalogs[locale] as Record<string, unknown>;
      for (const def of SETTING_DEFS) {
        const visible = lookup(catalog, def.labelKey);
        const label = lookup(catalog, `search.settingEntries.${def.id}.label`);
        if (visible === undefined) problems.push(`${locale}: ${def.labelKey} fehlt`);
        else if (label !== visible) problems.push(`${locale}: search.settingEntries.${def.id}.label = «${label}», Seite: «${visible}» (${def.labelKey})`);
      }
      for (const [id, key] of Object.entries(SETTING_SECTIONS)) {
        if (lookup(catalog, `search.settingSections.${id}`) !== lookup(catalog, key)) problems.push(`${locale}: search.settingSections.${id} ≠ ${key}`);
      }
    }
    expect(problems).toEqual([]);
  });

  it("findet einzelne Felder mit Unterzeile «Seite › Abschnitt»", () => {
    const admin = buildStaticEntries(sessionFor("admin"), tNav, tSearch);
    const iban = rankEntries(admin, "iban")[0];
    expect(iban).toMatchObject({ id: "setting:orgIban", group: "settings", href: "/tenant-settings#org-iban" });
    expect(iban.sublabel).toContain(" › ");
  });

  it.each([
    ["iban", "setting:orgIban"],
    ["uid", "setting:orgUid"],
    ["logo", "setting:tenantLogo"],
    ["zwei-faktor", "setting:profileMfa"],
    ["passkey", "setting:profilePasskey"],
    ["verlauf assistent", "setting:assistantHistory"],
    ["sprache", "setting:profileLanguage"],
    ["rechnungsnummer", "setting:invoicePrefix"],
    ["zahlungsfrist", "setting:invoicePaymentTerms"],
    ["mahnung", "setting:bankReminders"],
    ["mwst", "setting:invoiceVat"],
    // andere Sprache findet den deutschen Treffer erst mit crossLanguageKeywords (multilingual.test)
  ])("«%s» findet %s unter den angezeigten Treffern", (query, id) => {
    const admin = buildStaticEntries(sessionFor("admin"), tNav, tSearch);
    // Palette: 10 Menü-/Einstellungstreffer (global-search.tsx)
    expect(rankEntries(admin, query, 10).map((entry) => entry.id)).toContain(id);
  });

  it("zeigt Treffer nur mit Recht und Feature", () => {
    const admin = buildStaticEntries(sessionFor("admin"), tNav, tSearch);
    const reader = buildStaticEntries(sessionFor("reader"), tNav, tSearch);
    const ids = (entries: { id: string }[]) => new Set(entries.map((entry) => entry.id));
    expect(ids(admin).has("setting:orgIban")).toBe(true);
    expect(ids(reader).has("setting:orgIban")).toBe(false);
    expect([...ids(reader)].filter((id) => id.startsWith("setting:") && !id.startsWith("setting:profile"))).toEqual([]);
    // eigene Einstellungen (Profil) für alle
    expect(ids(reader).has("setting:profileLanguage")).toBe(true);
    // ohne Feature «invoicing» keine Rechnungseinstellungen
    const noInvoicing = buildStaticEntries(sessionFor("admin", ["finance"]), tNav, tSearch);
    expect([...ids(noInvoicing)].some((id) => id.startsWith("setting:invoice"))).toBe(false);
  });
});
