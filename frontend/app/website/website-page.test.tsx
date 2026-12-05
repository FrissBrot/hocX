import fs from "node:fs";
import path from "node:path";

import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { locales } from "@/i18n/locale-config.generated";
import type { PublicCustomer, PublicCustomerCount, PublicPlan, PublicPlanComparison } from "@/types/api";

// Landing Page v3: jede Sprache ohne fehlende Schlüssel; Preise, Abos, «enthalten ab», Kunden und
// Anzahl kommen aus den (gemockten) öffentlichen Endpunkten.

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
  return { code, name: code, description: null, price_monthly_rp: 1900, price_yearly_rp: 19000, included_user_limit: 10, included_storage_bytes: 5 * 1024 ** 3, is_featured: false, nonprofit_only: false, features: [], ...overrides };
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
        plan("Gross", { price_monthly_rp: 2900, price_yearly_rp: 29000, is_featured: true, features: [{ code: "abgabebox", name: "Abgabebox" }, { code: "task_packages", name: "Aufgabenpakete" }] }),
      ],
      // Kasse nur einzeln buchbar; Claude, Pendenzen-Bussen, Fotos teilen und Design gar nicht
      features: [{ code: "finance", name: "Finanzen", description: null, module: "finance", standalone_price_monthly_rp: 500 }],
    };
    render(await WebsitePage());

    const pricing = document.getElementById("preise") as HTMLElement;
    expect(within(pricing).getByRole("heading", { name: "Klein" })).toBeVisible();
    expect(within(pricing).getByText("CHF 90.–")).toBeVisible(); // jährlich ist vorgewählt
    expect(within(pricing).queryByText(/Speicher lässt sich als Paket/)).toBeNull();
    expect(within(pricing).getByText(/zählen nur Personen mit Login/)).toBeVisible();

    // Abgabebox-Reiter ab «Gross», Kasse als Zusatz, Claude gar nicht (weder Hinweis noch Abschnitt)
    expect(screen.getByRole("tab", { name: "Abgabebox" })).toBeVisible();
    const everyday = document.getElementById("mehr") as HTMLElement;
    expect(within(everyday).getByText("Als Zusatz buchbar")).toBeVisible();
    expect(within(everyday).getByText("Bussen für Absenzen, nach Ihrem Tarif")).toBeVisible();
    expect(document.getElementById("claude")).toBeNull();
    expect(screen.queryByText("Fragen Sie Ihre Protokolle mit Claude")).toBeNull();
  });

  it("zeigt Nonprofit-Abos nicht bei den kommerziellen Preisen, sondern als Hinweis auf /nonprofit", async () => {
    state.comparison = {
      plans: [
        plan("Starter", { price_monthly_rp: 0, price_yearly_rp: 0 }),
        plan("Gemeinnützig", { price_monthly_rp: 500, price_yearly_rp: 6000, nonprofit_only: true, features: [{ code: "photo_sharing", name: "Fotos teilen" }] }),
      ],
      features: [{ code: "photo_sharing", name: "Fotos teilen", description: null, module: "photos", standalone_price_monthly_rp: null }],
    };
    render(await WebsitePage());
    const pricing = document.getElementById("preise") as HTMLElement;
    expect(within(pricing).getByRole("heading", { name: "Starter" })).toBeVisible();
    expect(within(pricing).queryByRole("heading", { name: "Gemeinnützig" })).toBeNull();
    expect(within(pricing).getByRole("link", { name: "Mehr zu hocX Nonprofit" })).toHaveAttribute("href", "/website/nonprofit");
    // Vergleich ohne Nonprofit-Abo und ohne Funktionen, die nur dort enthalten sind
    const compare = document.getElementById("vergleich") as HTMLElement;
    expect(within(compare).queryByText("Gemeinnützig")).toBeNull();
    expect(within(compare).queryByText("Fotos teilen")).toBeNull();
  });

  it("ohne Nonprofit-Abo im Katalog fehlt der Hinweis", async () => {
    state.comparison = { plans: [plan("Basis")], features: [] };
    render(await WebsitePage());
    expect(screen.queryByRole("link", { name: "Mehr zu hocX Nonprofit" })).toBeNull();
  });

  it("ohne Abgabebox im Katalog fehlt der Reiter, mit Claude erscheint der Abschnitt", async () => {
    state.comparison = {
      plans: [plan("Basis", { features: [{ code: "claude_access", name: "Claude" }, { code: "finance", name: "Finanzen" }, { code: "todo_fines", name: "Bussen" }] })],
      features: [],
    };
    render(await WebsitePage());
    expect(screen.queryByRole("tab", { name: "Abgabebox" })).toBeNull();
    expect(document.getElementById("claude")).not.toBeNull();
    expect(screen.getByText(/liegengebliebene Pendenzen, nach Ihrem Tarif/)).toBeVisible();
  });

  it("Hero zeigt die Neuheit der letzten Version, FAQ nennt Mitgliederlimit und Kinderfotos", async () => {
    const { WEBSITE_RELEASES, featureVersionLabel } = await import("@/lib/website/releases");
    render(await WebsitePage());
    const latest = WEBSITE_RELEASES[0];
    const badge = screen.getByRole("link", { name: new RegExp(featureVersionLabel(latest.version).replaceAll(".", "\\.")) });
    expect(badge).toHaveAttribute("href", `/website/changes#v${latest.version.replaceAll(".", "-")}`);
    expect(badge.textContent).toContain(latest.title.de);
    expect(screen.getByText("Zählen alle Mitglieder zum Benutzerlimit?")).toBeVisible();
    expect(screen.getByText("Wie schützt hocX Fotos von Kindern?")).toBeVisible();
  });

  it("nennt nur freigegebene Kunden und sonst die gerundete Anzahl", async () => {
    state.customers = [{ name: "Verein Freigegeben", logo: null }];
    state.count = { organizations_at_least: 40 };
    render(await WebsitePage());
    const customers = screen.getByRole("region", { name: "Im Einsatz bei" });
    expect(within(customers).getByText("Verein Freigegeben")).toBeVisible();
    expect(within(customers).getByText("Über 40 Organisationen arbeiten mit hocX.")).toBeVisible();
  });

  it("Aufbau wie im Design v3: Fakten, Warum hocX, Im Alltag, Sicherheit mit beigezogenen Dienstleistern", async () => {
    render(await WebsitePage());
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Von der Sitzung zum fertigen Protokoll. Ohne Nacharbeit.");
    const facts = screen.getByRole("region", { name: "Auf einen Blick" });
    expect(within(facts).getByText(`In ${locales.length} Sprachen`)).toBeVisible();
    expect(screen.getByRole("img", { name: /^Heute: Protokoll in Word/ })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Mit hocX" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Und vieles mehr, in jedem Abo." })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Ihre Daten gehören Ihnen." })).toBeVisible();
    expect(screen.getAllByRole("link", { name: "Beigezogene Dienstleister" }).length).toBe(2); // Sicherheit und Fusszeile
    expect(screen.queryByText(/Unterauftragsbearbeiter/)).toBeNull();
    // Abschnitte in der Reihenfolge des Designs
    const ids = [...document.querySelectorAll("main section[id]")].map((section) => section.id);
    expect(ids).toEqual(["ablauf", "warum", "preise", "produkt", "mehr", "fuer-wen", "sicherheit"]);
    // Die Liste der Neuigkeiten steht nicht mehr auf der Startseite
    expect(document.getElementById("neu")).toBeNull();
  });

  it("nennt den Hosting-Satz der Datenschutzerklärung in den Fragen", async () => {
    render(await WebsitePage());
    const legal = loadMessages("de").legal as { privacy: { sections: { recipients: { list1: { hosting: string } } } } };
    const hosting = legal.privacy.sections.recipients.list1.hosting;
    expect(document.body.textContent).toContain(hosting);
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
    expect(screen.getAllByText("Server in der EU").length).toBeGreaterThan(0);
    expect(screen.getByText("Server und Backups stehen in der EU.")).toBeVisible();
    expect(text).not.toMatch(/Jubla|Pfadi|Deutschland|Server in Europa/);
    // Verkaufsseite in Alltagssprache: keine Werkzeug- oder Fachbegriffe
    for (const term of ["Borg", "AES", "Storage Box", "ClamAV", "S3", "WebDAV", "CalDAV", "MCP", "GPS", "RLS", "SHA-256"]) expect(text).not.toContain(term);
  });

  it("zeigt Statusseite und Echtheitsprüfung nur, wenn konfiguriert", async () => {
    const first = render(await WebsitePage());
    expect(screen.queryByRole("link", { name: "Statusseite" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Echtheit prüfen" })).toBeNull();
    first.unmount();
    vi.stubEnv("HOCX_STATUS_PAGE_URL", "https://status.example.test");
    vi.stubEnv("DOCUMENT_VERIFY_BASE_URL", "https://pruefen.example.test/verify");
    render(await WebsitePage());
    expect(screen.getByRole("link", { name: "Statusseite" })).toHaveAttribute("href", "https://status.example.test");
    expect(screen.getByRole("link", { name: "Echtheit prüfen" })).toHaveAttribute("href", "https://pruefen.example.test/verify");
    vi.unstubAllEnvs();
  });
});
