import { loadMessages as loadCatalog } from "@/i18n/load-messages";
import path from "node:path";

import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { locales } from "@/i18n/locale-config.generated";
import { localized } from "@/lib/website/releases";
import { ROADMAP, ROADMAP_COLUMNS } from "@/lib/website/roadmap";

// Roadmap (/roadmap): jede Sprache ohne fehlende Schlüssel, alle Punkte aus roadmap.json erscheinen,
// keine Versionen/Termine in den Karten, Filter nach Bereich, Sicherheit nur als Link, Entwurf in
// der Produktion nicht erreichbar.

const state = vi.hoisted(() => ({ locale: "de", errors: [] as string[] }));

function loadMessages(locale: string): Record<string, unknown> {
  return loadCatalog(path.join(__dirname, "..", "..", "..", "messages"), locale);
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
vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn() }),
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
}));

import WebsiteRoadmapPage from "./page";

afterEach(() => {
  state.errors = [];
  state.locale = "de";
  vi.unstubAllEnvs();
});

const allItems = ROADMAP_COLUMNS.flatMap((column) => ROADMAP.columns[column]);

describe("WebsiteRoadmapPage", () => {
  for (const locale of locales) {
    it(`rendert auf ${locale} ohne MISSING_MESSAGE und mit allen Punkten`, async () => {
      state.locale = locale;
      const { container } = render(await WebsiteRoadmapPage());
      expect(state.errors).toEqual([]);
      expect(screen.getByRole("heading", { level: 1 })).toBeVisible();
      const content = container.textContent ?? "";
      expect(allItems.filter((item) => !content.includes(localized(item.title, locale))).map((item) => item.id)).toEqual([]);
      // Karten ohne Versionen oder Jahreszahlen
      for (const card of container.querySelectorAll(".ws-rm-item")) expect(card.textContent).not.toMatch(/\d+\.\d+|20\d\d/);
    });
  }

  it("filtert nach Bereich und verlinkt Sicherheit nur allgemein", async () => {
    render(await WebsiteRoadmapPage());
    const total = document.querySelectorAll(".ws-rm-item").length;
    expect(total).toBe(allItems.length);
    fireEvent.click(screen.getByRole("button", { name: "Sitzungen" }));
    expect(screen.getByRole("button", { name: "Sitzungen" }).getAttribute("aria-pressed")).toBe("true");
    const shown = document.querySelectorAll(".ws-rm-item").length;
    expect(shown).toBe(allItems.filter((item) => item.area === "sitzungen").length);
    expect(shown).toBeLessThan(total);
    expect(screen.getByRole("link", { name: "Sicherheitsseite" }).getAttribute("href")).toBe("/website/security");
    expect(screen.getAllByRole("link", { name: "Wunsch melden" })[0].getAttribute("href")).toMatch(new RegExp(`^mailto:${ROADMAP.contact_email}\\?subject=`));
  });

  it("ist als Entwurf in der Produktion nicht erreichbar", async () => {
    vi.stubEnv("HOCX_VERSION", "1.14.0");
    vi.stubEnv("HOCX_ENVIRONMENT", "production");
    if (ROADMAP.published) {
      render(await WebsiteRoadmapPage());
      expect(screen.queryByRole("note")).toBeNull();
    } else {
      await expect(WebsiteRoadmapPage()).rejects.toThrow("NEXT_NOT_FOUND");
    }
  });
});
