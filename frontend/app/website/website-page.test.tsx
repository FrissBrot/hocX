import fs from "node:fs";
import path from "node:path";

import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { locales } from "@/i18n/locale-config.generated";
import { WEBSITE_RELEASES } from "@/lib/website/releases";
import type { PublicCustomer, PublicCustomerCount, PublicPlan, PublicPlanComparison } from "@/types/api";

// Landing Page v2: jede Sprache ohne fehlende Schlüssel; Preise, Abos, «enthalten ab», Kunden und
// Anzahl kommen aus den (gemockten) öffentlichen Endpunkten, Neuigkeiten aus website/content.

const state = vi.hoisted(() => ({
  locale: "de",
  errors: [] as string[],
  comparison: null as PublicPlanComparison | null,
  customers: [] as PublicCustomer[],
  count: null as PublicCustomerCount | null,
}));

function loadMessages(locale: string): Record<string, unknown> {
  const dir = path.join(__dirname, "..", "..", "messages", locale);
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

import { clearWebsitePublicData } from "@/lib/website/public-data";

import WebsitePage from "./page";

function plan(code: string, overrides: Partial<PublicPlan> = {}): PublicPlan {
  return { code, name: code, description: null, price_monthly_rp: 1900, price_yearly_rp: 19000, included_user_limit: 10, included_storage_bytes: 5 * 1024 ** 3, is_featured: false, features: [], ...overrides };
}

afterEach(() => {
  clearWebsitePublicData();
  state.errors = [];
  state.locale = "de";
  state.comparison = null;
  state.customers = [];
  state.count = null;
});

describe("WebsitePage", () => {
  for (const locale of locales) {
    it(`rendert auf ${locale} ohne MISSING_MESSAGE`, async () => {
      state.locale = locale;
      state.comparison = { plans: [plan("Basis")], features: [], storage_packages_available: true };
      render(await WebsitePage());
      expect(state.errors).toEqual([]);
      expect(screen.getByRole("heading", { level: 1 })).toBeVisible();
    });
  }

  it("zeigt Abos, «enthalten ab» und nur buchbare Funktionen aus dem Katalog", async () => {
    state.comparison = {
      plans: [
        plan("Klein", { price_monthly_rp: 900, price_yearly_rp: 9000 }),
        plan("Gross", { price_monthly_rp: 2900, price_yearly_rp: 29000, is_featured: true, features: [{ code: "abgabebox", name: "Abgabebox" }, { code: "custom_roles", name: "Eigene Rollen" }] }),
      ],
      // custom_domain fehlt: weder in einem Abo noch einzeln buchbar
      features: [{ code: "finance", name: "Finanzen", description: null, module: "finance", standalone_price_monthly_rp: 500 }],
    };
    render(await WebsitePage());

    const pricing = document.getElementById("preise") as HTMLElement;
    expect(within(pricing).getByRole("heading", { name: "Klein" })).toBeVisible();
    expect(within(pricing).getByText("CHF 90.–")).toBeVisible(); // jährlich ist vorgewählt
    expect(within(pricing).queryByText(/Speicher lässt sich als Paket/)).toBeNull();

    // Rollen nur ab «Gross», Kasse nur einzeln, eigene Domain gar nicht (nicht buchbar)
    expect(screen.getAllByText("Enthalten ab Gross").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Als Zusatz buchbar").length).toBeGreaterThan(0);
    expect(screen.queryByText("Eigene Domain")).toBeNull();
  });

  it("nennt nur freigegebene Kunden und sonst die gerundete Anzahl", async () => {
    state.customers = [{ name: "Verein Freigegeben", logo: null }];
    state.count = { organizations_at_least: 40 };
    render(await WebsitePage());
    const customers = screen.getByRole("region", { name: "Im Einsatz bei" });
    expect(within(customers).getByText("Verein Freigegeben")).toBeVisible();
    expect(within(customers).getByText("Über 40 Organisationen arbeiten mit hocX.")).toBeVisible();
  });

  it("zeigt die Neuigkeiten der letzten Feature-Version und Hosting aus der Datenschutzerklärung", async () => {
    render(await WebsitePage());
    const latest = WEBSITE_RELEASES[0];
    const news = document.getElementById("neu") as HTMLElement;
    expect(within(news).getByText(`Neu in hocX ${latest.version.replace(/\.0$/, "")}`)).toBeVisible();
    expect(within(news).getByText(latest.items[0].title.de as string)).toBeVisible();
    const legal = loadMessages("de").legal as { privacy: { sections: { recipients: { list1: { hosting: string } } } } };
    expect(screen.getAllByText(legal.privacy.sections.recipients.list1.hosting).length).toBeGreaterThan(0);
  });

  it("beantwortet Kündigung und Preise wörtlich aus den Nutzungsbedingungen, die Datensicherung ohne Werkzeugnamen", async () => {
    render(await WebsitePage());
    const legal = loadMessages("de").legal as {
      terms: { sections: { termination: { p1: string; p3: string }; pricing: { p2: string; p5: string } } };
    };
    const { termination, pricing } = legal.terms.sections;
    expect(screen.getByText(new RegExp(termination.p3.slice(0, 40).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")))).toBeInTheDocument();
    expect(screen.getByText(new RegExp(pricing.p5.slice(0, 40).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")))).toBeInTheDocument();
    const text = document.body.textContent ?? "";
    expect(screen.getByText("Verschlüsselte Backups")).toBeVisible();
    // Einheitliche Standortangabe, keine Verbandsnamen, Benutzerlimit zählt nur Logins
    expect(screen.getAllByText(/Server und Backups in der EU/).length).toBeGreaterThan(0);
    expect(text).not.toMatch(/Jubla|Pfadi|Deutschland|Server in Europa/);
    expect(screen.getAllByText(/zählen nur Personen mit Login/).length).toBeGreaterThan(0);
    expect(screen.getByText("Per Tastatur bedienbar")).toBeVisible();
    // Verkaufsseite in Alltagssprache: keine Werkzeug- oder Fachbegriffe
    for (const term of ["Borg", "AES", "Storage Box", "ClamAV", "S3", "WebDAV", "CalDAV", "MCP", "GPS", "RLS", "SHA-256"]) expect(text).not.toContain(term);
  });

  it("zeigt Statusseite und Echtheitsprüfung nur, wenn konfiguriert", async () => {
    const first = render(await WebsitePage());
    expect(screen.queryByRole("link", { name: "Statusseite" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Echtheit prüfen" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Prüfseite öffnen →" })).toBeNull();
    first.unmount();
    vi.stubEnv("HOCX_STATUS_PAGE_URL", "https://status.example.test");
    vi.stubEnv("DOCUMENT_VERIFY_BASE_URL", "https://pruefen.example.test/verify");
    render(await WebsitePage());
    expect(screen.getByRole("link", { name: "Statusseite" })).toHaveAttribute("href", "https://status.example.test");
    expect(screen.getByRole("link", { name: "Echtheit prüfen" })).toHaveAttribute("href", "https://pruefen.example.test/verify");
    expect(screen.getByRole("link", { name: "Prüfseite öffnen →" })).toHaveAttribute("href", "https://pruefen.example.test/verify");
    vi.unstubAllEnvs();
  });
});
