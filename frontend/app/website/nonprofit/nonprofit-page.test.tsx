import fs from "node:fs";
import path from "node:path";

import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { locales } from "@/i18n/locale-config.generated";
import type { PublicPlan, PublicPlanComparison } from "@/types/api";

// «hocX Nonprofit»: jede Sprache ohne fehlende Schlüssel, für alle nicht gewinnorientierten
// Organisationen (nicht nur Jugend), keine Preise oder Konditionen, buchbare Funktionen nur laut Katalog.

const state = vi.hoisted(() => ({
  locale: "de",
  errors: [] as string[],
  comparison: null as PublicPlanComparison | null,
}));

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
  };
});
vi.mock("next/headers", () => ({ headers: async () => new Headers({ host: "www.example.ch" }) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));
vi.mock("@/lib/api/client", () => ({
  backendFetch: async (url: string) => (url === "/api/public/plan-comparison" ? state.comparison : null),
}));

import WebsiteNonprofitPage from "./page";

function plan(code: string, overrides: Partial<PublicPlan> = {}): PublicPlan {
  return { code, name: code, description: null, price_monthly_rp: 1900, price_yearly_rp: 19000, included_user_limit: 10, included_storage_bytes: 5 * 1024 ** 3, is_featured: false, features: [], ...overrides };
}

afterEach(() => {
  state.errors = [];
  state.locale = "de";
  state.comparison = null;
  vi.unstubAllEnvs();
});

describe("WebsiteNonprofitPage", () => {
  for (const locale of locales) {
    it(`rendert auf ${locale} ohne MISSING_MESSAGE`, async () => {
      state.locale = locale;
      render(await WebsiteNonprofitPage());
      expect(state.errors).toEqual([]);
      expect(screen.getByRole("heading", { level: 1 })).toBeVisible();
    });
  }

  it("richtet sich an alle Tätigkeitsbereiche ohne Betonung des Alters, mit eigenem Jugendabschnitt ohne Preise", async () => {
    render(await WebsiteNonprofitPage());
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Wer etwas für die Gesellschaft leistet, verdient gute Werkzeuge.");
    expect(document.body.textContent).not.toMatch(/Alter|Senior/);
    const areas = within(screen.getByRole("list", { name: "Zum Beispiel" })).getAllByRole("listitem").map((item) => item.textContent);
    expect(areas).toEqual(["Jugendarbeit", "Soziales Engagement", "Sport und Bewegung", "Kultur und Musik", "Natur und Umwelt", "Nachbarschaft und Quartier"]);
    for (const title of ["Turn- und Sportgruppen", "Chor, Theater und Kultur", "Soziale und ökologische Projekte"]) expect(screen.getByRole("heading", { name: title })).toBeVisible();
    const youth = document.getElementById("jugend") as HTMLElement;
    for (const title of ["Leitungssitzungen", "Lager mit eCamp", "Lagerfotos"]) expect(within(youth).getByText(title)).toBeVisible();
    expect(within(youth).getByText(/Jubla-Scharen, Pfadi- und Cevi-Abteilungen/)).toBeVisible();
    expect(document.body.textContent).not.toMatch(/J\+S/);
    expect(within(youth).getByText(/kein Angebot dieser Verbände/)).toBeVisible();
    expect(screen.getByText(/Eine steuerliche Gemeinnützigkeit setzen wir nicht voraus/)).toBeVisible();
    expect(screen.getByRole("heading", { name: "Fotos von Kindern geschützt." })).toBeVisible();
    expect(document.body.textContent).not.toMatch(/CHF|Selbstkosten/);
    // Ohne Katalog verspricht die Seite nichts Buchbares als «enthalten ab»
    expect(screen.queryByText(/Enthalten ab/)).toBeNull();
  });

  it("Anfrage per E-Mail mit Betreff, an die Kontaktadresse oder die Betreiberadresse", async () => {
    const first = render(await WebsiteNonprofitPage());
    expect(screen.getByRole("link", { name: "Nonprofit-Konditionen anfragen" }).getAttribute("href")).toMatch(/^mailto:info@hocx\.ch\?subject=/);
    first.unmount();
    vi.stubEnv("WEBSITE_CONTACT_EMAIL", "kontakt@example.test");
    render(await WebsiteNonprofitPage());
    const href = screen.getByRole("link", { name: "Nonprofit-Konditionen anfragen" }).getAttribute("href") ?? "";
    expect(href.startsWith("mailto:kontakt@example.test?subject=")).toBe(true);
    expect(decodeURIComponent(href.split("subject=")[1])).toBe("hocX Nonprofit – Anfrage");
  });

  it("Abgabebox und Bussen nur, wenn laut Katalog buchbar", async () => {
    state.comparison = { plans: [plan("Basis"), plan("Gross", { features: [{ code: "abgabebox", name: "Abgabebox" }] })], features: [] };
    const first = render(await WebsiteNonprofitPage());
    const grid = document.querySelector(".ws-engagement-grid") as HTMLElement; // allgemeine Funktionen
    expect(within(grid).getByText("Abgabebox")).toBeVisible();
    expect(within(grid).getByText("Enthalten ab Gross")).toBeVisible();
    expect(within(document.getElementById("jugend") as HTMLElement).queryByText("Bussen")).toBeNull();
    first.unmount();

    state.comparison = { plans: [plan("Basis", { features: [{ code: "finance", name: "Finanzen" }, { code: "todo_fines", name: "Bussen" }] })], features: [] };
    render(await WebsiteNonprofitPage());
    expect(screen.getByText(/Bussen für Absenzen und liegengebliebene Pendenzen/)).toBeVisible();
    expect(screen.queryByText("Abgabebox")).toBeNull();
  });
});
