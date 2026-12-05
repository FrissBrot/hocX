import fs from "node:fs";
import path from "node:path";

import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { locales } from "@/i18n/locale-config.generated";
import { SECURITY_CLAIMS, pick } from "@/lib/website/security-claims";

// Sicherheitsseite (/security): jede Sprache ohne fehlende Schlüssel, jede Aussage aus
// security-claims.json erscheint (keine geht beim Aufbau verloren), Geplantes ist als geplant
// markiert, Belege und Meldeweg verlinken auf GitHub.

const state = vi.hoisted(() => ({ locale: "de", errors: [] as string[] }));

function loadMessages(locale: string): Record<string, unknown> {
  const dir = path.join(__dirname, "..", "..", "..", "messages", locale);
  const messages: Record<string, unknown> = {};
  for (const name of fs.readdirSync(dir)) {
    if (name.endsWith(".json")) messages[name.slice(0, -5)] = JSON.parse(fs.readFileSync(path.join(dir, name), "utf-8"));
  }
  return messages;
}

vi.mock("next-intl/server", async (importOriginal) => {
  const actual = await importOriginal<typeof import("next-intl/server")>();
  const { createTranslator } = await import("next-intl");
  return {
    ...actual,
    getTranslations: async (namespace?: string) =>
      createTranslator({ locale: state.locale, messages: loadMessages(state.locale), namespace, onError: (error) => state.errors.push(String(error.code ?? error.message)) }),
    getLocale: async () => state.locale,
    getMessages: async () => loadMessages(state.locale),
  };
});
vi.mock("next/headers", () => ({ headers: async () => new Headers({ host: "www.example.ch" }) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));

import WebsiteSecurityPage from "./page";

afterEach(() => {
  state.errors = [];
  state.locale = "de";
});

describe("WebsiteSecurityPage", () => {
  for (const locale of locales) {
    it(`rendert auf ${locale} ohne MISSING_MESSAGE und mit allen Aussagen`, async () => {
      state.locale = locale;
      const { container } = render(await WebsiteSecurityPage());
      expect(state.errors).toEqual([]);
      expect(screen.getByRole("heading", { level: 1 })).toBeVisible();
      const content = (container.textContent ?? "").replace(/\s+/g, " ");
      const missing = SECURITY_CLAIMS.claims.filter((claim) => !content.includes(pick(claim.text, locale).replace(/\s+/g, " "))).map((claim) => claim.id);
      expect(missing).toEqual([]);
    });
  }

  it("markiert Geplantes mit der Zielversion und nie als vorhanden", async () => {
    render(await WebsiteSecurityPage());
    const planned = SECURITY_CLAIMS.claims.filter((claim) => claim.status === "geplant");
    expect(planned.length).toBeGreaterThan(0);
    for (const claim of planned) {
      const box = screen.getByText(pick(claim.title, "de")).closest(".ws-sec-planned") as HTMLElement;
      expect(within(box).getByText(`Geplant · hocX ${claim.planned_version}`)).toBeVisible();
    }
  });

  it("verlinkt Meldeweg, Register, Belege und Sicherheitsseite", async () => {
    render(await WebsiteSecurityPage());
    expect(screen.getByRole("link", { name: "Vertraulich melden" }).getAttribute("href")).toBe(SECURITY_CLAIMS.report_url);
    expect(screen.getByRole("link", { name: "Sicherheitsregister ansehen" }).getAttribute("href")).toBe(`${SECURITY_CLAIMS.repository_url}/blob/main/security-audit/REGISTER.md`);
    const evidence = document.querySelectorAll(".ws-sec-evidence a");
    expect(evidence.length).toBeGreaterThan(20);
    for (const link of evidence) expect(link.getAttribute("href")).toMatch(/^https:\/\/github\.com\/FrissBrot\/hocX\/blob\/main\//);
    // Kopfzeile: «Sicherheit» ist die aktuelle Seite, Fusszeile verlinkt sie
    const current = screen.getAllByRole("link", { name: "Sicherheit" }).find((link) => link.getAttribute("aria-current") === "page");
    expect(current?.getAttribute("href")).toBe("/website/security");
    // Registerzahlen aus dem Register (erzeugt), nicht fest im Code
    expect(screen.getByRole("img", { name: new RegExp(`${SECURITY_CLAIMS.register.total} Einträge`) })).toBeInTheDocument();
  });
});
