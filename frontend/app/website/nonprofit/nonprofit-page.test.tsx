import fs from "node:fs";
import path from "node:path";

import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { locales } from "@/i18n/locale-config.generated";
import type { PublicCustomer, PublicCustomerCount, PublicPlan, PublicPlanComparison } from "@/types/api";

// hocX Nonprofit (/nonprofit): jede Sprache ohne fehlende Schlüssel; nur Nonprofit-Abos mit
// Katalogpreisen, CTA zum Antrag in den Einstellungen.

const state = vi.hoisted(() => ({
  locale: "de",
  errors: [] as string[],
  comparison: null as PublicPlanComparison | null,
  customers: [] as PublicCustomer[],
  count: null as PublicCustomerCount | null,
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
    getMessages: async () => loadMessages(state.locale),
  };
});
vi.mock("next/headers", () => ({ headers: async () => new Headers({ host: "www.example.ch" }) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));
vi.mock("@/lib/api/client", () => ({
  backendFetch: async (url: string) => {
    if (url === "/api/public/plan-comparison") return state.comparison;
    if (url === "/api/public/customers") return state.customers;
    if (url === "/api/public/customers/count") return state.count;
    return null;
  },
}));

import WebsiteNonprofitPage from "./page";

function plan(code: string, overrides: Partial<PublicPlan> = {}): PublicPlan {
  return { code, name: code, description: null, price_monthly_rp: 1900, price_yearly_rp: 19000, included_user_limit: 10, included_storage_bytes: 5 * 1024 ** 3, is_featured: false, nonprofit_only: false, features: [], ...overrides };
}

const CATALOG: PublicPlanComparison = {
  plans: [
    plan("Team", { price_monthly_rp: 2900, price_yearly_rp: 29000, features: [{ code: "finance", name: "Finanzen" }] }),
    plan("NP Basis", { price_monthly_rp: 500, price_yearly_rp: 6000, included_user_limit: 15, included_storage_bytes: 25 * 1024 ** 3, nonprofit_only: true }),
    plan("NP Plus", { price_monthly_rp: 1000, price_yearly_rp: 12000, included_user_limit: 50, included_storage_bytes: 100 * 1024 ** 3, nonprofit_only: true, features: [{ code: "finance", name: "Finanzen" }] }),
  ],
  features: [{ code: "finance", name: "Finanzen", description: null, module: "finance", standalone_price_monthly_rp: null }],
};

afterEach(() => {
  state.errors = [];
  state.locale = "de";
  state.comparison = null;
});

describe("WebsiteNonprofitPage", () => {
  for (const locale of locales) {
    it(`rendert auf ${locale} ohne MISSING_MESSAGE`, async () => {
      state.locale = locale;
      state.comparison = CATALOG;
      render(await WebsiteNonprofitPage());
      expect(state.errors).toEqual([]);
      expect(screen.getByRole("heading", { level: 1 })).toBeVisible();
    });
  }

  it("zeigt nur die Nonprofit-Abos mit Preisen und Limits aus dem Katalog", async () => {
    state.comparison = CATALOG;
    render(await WebsiteNonprofitPage());
    const plans = document.getElementById("abos") as HTMLElement;
    expect(within(plans).getByRole("heading", { name: "NP Basis" })).toBeVisible();
    expect(within(plans).getByRole("heading", { name: "NP Plus" })).toBeVisible();
    expect(within(plans).queryByRole("heading", { name: "Team" })).toBeNull();
    expect(within(plans).getByText("CHF 60.–")).toBeVisible();
    expect(within(plans).getByText("oder CHF 5.– monatlich")).toBeVisible();
    expect(within(plans).getByText("CHF 120.–")).toBeVisible();
    expect(within(plans).getByText("Bis 50 Benutzer")).toBeVisible();
    expect(within(plans).getByText("100 GB Speicher")).toBeVisible();
    // CTA: Antrag bzw. Abo-Auswahl in den Einstellungen
    for (const link of within(plans).getAllByRole("link", { name: "Nonprofit-Status beantragen" })) {
      expect(link.getAttribute("href")).toMatch(/\/tenant-settings\/abo\?tab=nonprofit$/);
    }
    // «Enthalten in …» bezieht sich auf die Nonprofit-Abos (Kasse nur in NP Plus)
    expect(screen.getAllByText("Enthalten in NP Plus").length).toBeGreaterThan(0);
    // Starter ohne Preis vorhanden -> «Kostenlos starten» nur, wenn der Katalog es hergibt
    expect(screen.queryByRole("link", { name: "Kostenlos starten" })).toBeNull();
  });

  it("nennt «kostenlos» nur mit einem Gratis-Abo im Katalog und hat ohne Nonprofit-Abos einen Hinweis", async () => {
    state.comparison = { plans: [plan("Starter", { price_monthly_rp: 0, price_yearly_rp: 0 })], features: [] };
    render(await WebsiteNonprofitPage());
    expect(screen.getByRole("link", { name: "Kostenlos starten" })).toBeVisible();
    expect(screen.getByText(/Nonprofit-Abos sind gerade nicht verfügbar/)).toBeVisible();
  });

  it("Jugendabschnitt und Funktionen nur, wenn in einem Nonprofit-Abo buchbar (Gestaltung PR 249)", async () => {
    const np = (code: string, features: { code: string; name: string }[] = []) => plan(code, { nonprofit_only: true, features });
    state.comparison = { plans: [plan("Team", { features: [{ code: "todo_fines", name: "Bussen" }, { code: "finance", name: "Finanzen" }] }), np("NP Basis"), np("NP Plus", [{ code: "abgabebox", name: "Abgabebox" }])], features: [] };
    const first = render(await WebsiteNonprofitPage());
    const youth = document.getElementById("jugend") as HTMLElement;
    for (const title of ["Leitungssitzungen", "Lager mit eCamp", "Lagerfotos"]) expect(within(youth).getByText(title)).toBeVisible();
    expect(within(youth).getByText(/kein Angebot dieser Verbände/)).toBeVisible();
    // Kasse/Bussen nur im kommerziellen Abo -> auf der Nonprofit-Seite nicht angeboten
    expect(within(youth).queryByText("Bussen")).toBeNull();
    expect(screen.queryByText("Kasse")).toBeNull();
    expect(screen.getAllByText("Enthalten in NP Plus").length).toBeGreaterThan(0);
    first.unmount();

    state.comparison = { plans: [np("NP Basis", [{ code: "finance", name: "Finanzen" }])], features: [] };
    render(await WebsiteNonprofitPage());
    expect(screen.getByText("Bussen für Absenzen, nach Ihrem Tarif. Kassierte Bussen landen direkt in der Kasse.")).toBeVisible();
    expect(screen.queryByText("Abgabebox")).toBeNull();
  });
});
