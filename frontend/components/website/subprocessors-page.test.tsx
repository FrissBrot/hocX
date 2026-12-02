import { readFileSync } from "node:fs";
import { join } from "node:path";

import { render, screen } from "@testing-library/react";
import { createTranslator } from "next-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({ locale: "de", list: null as unknown }));

function loadMessages(locale: string) {
  const read = (name: string) => JSON.parse(readFileSync(join(process.cwd(), "messages", locale, `${name}.json`), "utf-8"));
  return { legal: read("legal"), website: read("website") };
}

vi.mock("next-intl/server", () => ({
  getTranslations: async (namespace?: string) => createTranslator({ locale: state.locale, messages: loadMessages(state.locale), namespace: namespace as never }),
  getLocale: async () => state.locale,
}));
vi.mock("next/headers", () => ({ headers: async () => new Headers({ host: "www.example.ch" }) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));
vi.mock("@/lib/api/client", () => ({ backendFetch: async () => state.list }));

import { SubprocessorsPage } from "./subprocessors-page";
import { locales } from "@/i18n/locale-config.generated";

describe("SubprocessorsPage (öffentliche Seite «Beigezogene Dienstleister»)", () => {
  beforeEach(() => {
    state.locale = "de";
    state.list = null;
  });

  it("zeigt die Tabelle Anbieter | Zweck | Staat | Datenkategorien und den Stand", async () => {
    state.list = {
      items: [{ name: "Beispiel Hosting AG", purpose: "Betrieb der Server", country: "Schweiz", data_categories: "Alle Daten der Plattform" }],
      changed_at: "2026-11-28T10:00:00Z",
    };
    const { container } = render(await SubprocessorsPage());

    expect(screen.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Anbieter", "Zweck", "Staat", "Datenkategorien"]);
    expect(screen.getByRole("rowheader", { name: "Beispiel Hosting AG" })).toBeTruthy();
    expect(container.textContent).toContain("2026");
    // Tabelle ist per Tastatur erreichbar (horizontal scrollbar auf schmalen Bildschirmen)
    expect(screen.getByRole("region", { name: "Beigezogene Dienstleister" })).toHaveAttribute("tabindex", "0");
    expect(container.querySelector('nav.ws-nav a[aria-current="page"]')?.textContent).toBe("Beigezogene Dienstleister");
  });

  it("zeigt bei leerer Liste «wird ergänzt» und keine Tabelle", async () => {
    state.list = { items: [], changed_at: null };
    render(await SubprocessorsPage());

    expect(screen.getByRole("status").textContent).toBe("Die Liste wird ergänzt.");
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("sagt ehrlich, wenn die Liste nicht abrufbar ist (nicht «leer»)", async () => {
    state.list = null;
    render(await SubprocessorsPage());

    expect(screen.getByRole("status").textContent).toContain("nicht abrufbar");
  });

  it("rendert Einträge als Text, nie als HTML", async () => {
    state.list = { items: [{ name: "<img src=x onerror=alert(1)>", purpose: "<b>x</b>", country: "CH", data_categories: "-" }], changed_at: null };
    const { container } = render(await SubprocessorsPage());

    // Einziges Bild ist das Zeichen der Website in Kopf- und Fusszeile
    expect(container.querySelector("main img")).toBeNull();
    expect([...container.querySelectorAll("img")].every((img) => img.classList.contains("ws-brand-icon"))).toBe(true);
    expect(container.querySelector("tbody b")).toBeNull();
    expect(screen.getByRole("rowheader").textContent).toBe("<img src=x onerror=alert(1)>");
  });

  it("ist in allen Sprachen übersetzt", async () => {
    for (const locale of locales) {
      state.locale = locale;
      state.list = { items: [], changed_at: null };
      const { container, unmount } = render(await SubprocessorsPage());
      expect(container.querySelector("h1")?.textContent).toBe(loadMessages(locale).legal.subprocessors.title);
      unmount();
    }
  });
});
