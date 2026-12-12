import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const toastMock = vi.fn();

vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }) }));
vi.mock("qrcode", () => ({ default: { toDataURL: vi.fn(() => Promise.resolve("data:image/png;base64,QR")) } }));

import { SetupWizard } from "./setup-wizard";
import { setupStepUrl } from "./setup-preview";
import { brandChoiceFrom, brandTokensWith } from "./steps/brand-step";
import { guessDevice } from "./steps/info-steps";
import { testSession, testState, testStep, testTenant } from "./setup-test-data";
import type { BrandTokens } from "@/lib/documents/layout";
import type { SessionInfo, SetupStep, SetupStepKey } from "@/types/api";

function renderStep(step: SetupStep, session: SessionInfo = testSession) {
  return render(
    <SetupWizard data={{ initialState: testState([step]), session, tenant: testTenant, dpa: null, requestedStep: step.key as SetupStepKey }} />
  );
}

const BRAND_TOKENS = {
  derive_colors: true,
  colors: { primary: "#174B7A", secondary: "#5B7F6A", custom: [] }, // design-ok: Testdaten (Dokumentfarben)
  typography: { body: { builtin: "inter", asset_ids: [] }, heading: { builtin: "inter", asset_ids: [] } },
  layout: { margins: { top: 22, right: 20, bottom: 22, left: 20 }, heading_style: "underline", table_style: "lines" },
} as unknown as BrandTokens;

describe("Einrichtung: Design-Details (Vorschau, QR, Erscheinungsbild, Termine, Handy)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    toastMock.mockReset();
  });

  it("baut die QR-Adresse ohne Token aus Origin und Schritt", () => {
    expect(setupStepUrl("https://verein.example.org/", "mobile")).toBe("https://verein.example.org/setup?step=mobile");
  });

  it("zeigt bei «Organisation» die Vorschau mit Seitenleiste und Einladung", () => {
    browserApiFetchMock.mockResolvedValue({});
    renderStep(testStep("profil", { group: "org" }));
    const preview = screen.getByRole("complementary", { name: "So sieht es aus" });
    expect(preview.textContent).toContain("Seitenleiste");
    expect(preview.textContent).toContain("Einladungs-E-Mail");
  });

  it("zeigt beim zweiten Faktor einen QR-Code, der den Schritt auf dem Handy öffnet", async () => {
    renderStep(testStep("security"));
    expect(await screen.findByRole("img", { name: "QR-Code, der diesen Schritt auf dem Handy öffnet" })).toBeTruthy();
  });

  it("liest Farbe, Schrift und Aufbau aus dem Erscheinungsbild und schreibt sie zurück", () => {
    expect(brandChoiceFrom(BRAND_TOKENS)).toEqual({ color: "#174B7A", font: "inter", layout: "classic" });
    const next = brandTokensWith(BRAND_TOKENS, { color: "#2E6B45", font: "liberation_serif", layout: "modern" });
    expect(next.colors.primary).toBe("#2E6B45");
    expect(next.colors.heading).toBe("#2E6B45");
    expect(next.typography.heading.builtin).toBe("liberation_serif");
    expect(next.layout.heading_style).toBe("bar");
    const compact = brandTokensWith(BRAND_TOKENS, { color: "#2E6B45", font: "inter", layout: "compact" });
    expect(compact.layout.margins.top).toBe(15);
    expect(BRAND_TOKENS.colors.primary).toBe("#174B7A"); // Original unverändert
  });

  it("speichert das Erscheinungsbild per Tastatur (Farbe wählen, Enter)", async () => {
    browserApiFetchMock.mockImplementation((url: string, init?: { method?: string }) => {
      if (url === "/api/document-brands" && !init?.method) {
        return Promise.resolve([{ id: "b1", name: "Standard", is_default: true, archived: false, lock_version: 3, tokens: BRAND_TOKENS }]);
      }
      if (url === "/api/document-brands/b1") return Promise.resolve({ id: "b1", lock_version: 4, tokens: BRAND_TOKENS });
      if (url === "/api/setup") return Promise.resolve(testState([testStep("brand", { group: "org", status: "done" })]));
      return Promise.resolve(undefined);
    });
    renderStep(testStep("brand", { group: "org" }));
    const forest = await screen.findByRole("radio", { name: "Waldgrün" });
    fireEvent.click(forest);
    // Vorschau: echtes Katalogdokument (1.13), Auswahl des Dokuments
    expect(screen.getByRole("complementary", { name: "So sehen eure Dokumente aus" }).textContent).toContain("Dokument aus dem Katalog");
    fireEvent.submit(document.getElementById("setup-step-form")!);
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/document-brands/b1", expect.objectContaining({ method: "PATCH" })));
    const call = browserApiFetchMock.mock.calls.find(([url]) => url === "/api/document-brands/b1")!;
    const body = JSON.parse((call[1] as { body: string }).body);
    expect(body.lock_version).toBe(3);
    expect(body.tokens.colors.primary).toBe("#2E6B45");
  });

  it("speichert die Wahl, bevor «Erscheinungsbild öffnen» das Document Studio zeigt", async () => {
    browserApiFetchMock.mockImplementation((url: string, init?: { method?: string }) => {
      if (url === "/api/document-brands" && !init?.method) {
        return Promise.resolve([{ id: "b1", name: "Standard", is_default: true, archived: false, lock_version: 3, tokens: BRAND_TOKENS }]);
      }
      if (url === "/api/document-brands/b1") return Promise.resolve({ id: "b1", lock_version: 4, tokens: BRAND_TOKENS });
      return Promise.resolve(undefined);
    });
    const tab = { opener: {} as unknown, location: { href: "" }, close: vi.fn() };
    const openSpy = vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
    try {
      renderStep(testStep("brand", { group: "org" }));
      const link = await screen.findByRole("link", { name: /Erscheinungsbild öffnen/ });
      fireEvent.click(await screen.findByRole("radio", { name: "Petrol" }));
      fireEvent.click(link);
      await waitFor(() => expect(tab.location.href).toMatch(/\/documents\/brand$/));
      expect(tab.opener).toBeNull();
      const call = browserApiFetchMock.mock.calls.find(([url, init]) => url === "/api/document-brands/b1" && (init as { method?: string })?.method === "PATCH")!;
      expect(JSON.parse((call[1] as { body: string }).body).tokens.colors.primary).toBe("#1E6470");
      // Danach gespeichert: «Weiter» schreibt nicht noch einmal
      const patches = () => browserApiFetchMock.mock.calls.filter(([url, init]) => url === "/api/document-brands/b1" && (init as { method?: string })?.method === "PATCH").length;
      expect(patches()).toBe(1);
    } finally {
      openSpy.mockRestore();
    }
  });

  it("nimmt A4-Fusszeile und Kontaktangaben aus den weiteren Angaben mit (Tastatur)", async () => {
    browserApiFetchMock.mockImplementation((url: string, init?: { method?: string }) => {
      if (url === "/api/document-brands" && !init?.method) {
        return Promise.resolve([{ id: "b1", name: "Standard", is_default: true, archived: false, lock_version: 3, tokens: BRAND_TOKENS }]);
      }
      if (url === "/api/document-assets") return Promise.resolve([]);
      if (url === "/api/document-brands/b1") return Promise.resolve({ id: "b1", lock_version: 4, tokens: BRAND_TOKENS });
      if (url === "/api/setup") return Promise.resolve(testState([testStep("brand", { group: "org", status: "done" })]));
      return Promise.resolve(undefined);
    });
    renderStep(testStep("brand", { group: "org" }));
    const summary = await screen.findByText("Fusszeile A4");
    for (const title of ["Logos", "Schriften", "Briefpapier"]) expect(screen.getByText(title)).toBeTruthy();
    fireEvent.click(summary);
    const toggle = screen.getByRole("switch", { name: "A4-Fusszeile mit den Angaben der Organisation" });
    toggle.focus();
    fireEvent.click(toggle);
    // 1.15: Angaben kommen aus der Organisation; das Telefon nur hier bewusst übersteuern
    fireEvent.click(screen.getByRole("button", { name: "Telefon nur hier übersteuern" }));
    fireEvent.change(await screen.findByRole("textbox", { name: "Telefon" }), { target: { value: "031 000 00 00" } });
    fireEvent.click(screen.getByRole("switch", { name: "Bank / IBAN anzeigen" }));
    fireEvent.submit(document.getElementById("setup-step-form")!);
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/document-brands/b1", expect.objectContaining({ method: "PATCH" })));
    const call = browserApiFetchMock.mock.calls.find(([url]) => url === "/api/document-brands/b1")!;
    const body = JSON.parse((call[1] as { body: string }).body);
    expect(body.tokens.layout.header_footer.footer_contact).toBe(true);
    expect(body.tokens.organization.phone).toBe("031 000 00 00");
    expect(body.tokens.layout.header_footer.footer_fields).not.toContain("iban");
  });

  it("bettet den Termin-Import ein und sperrt Feiertage ohne Recht «Externe Quellen»", async () => {
    browserApiFetchMock.mockResolvedValue(undefined);
    renderStep(testStep("events", { group: "meet" }));
    expect(screen.getByRole("checkbox", { name: "Feiertage und Schulferien" })).toBeDisabled();
    expect(screen.getByText("Braucht das Recht «Externe Quellen verwalten».")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Datei wählen" }));
    expect(await screen.findByRole("dialog")).toBeTruthy();
  });

  it("schlägt das Gerät aus dem Browser vor und zeigt am Computer den QR-Code", async () => {
    expect(guessDevice("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0)", true)).toBe("iphone");
    expect(guessDevice("Mozilla/5.0 (Linux; Android 14)", true)).toBe("android");
    expect(guessDevice("Mozilla/5.0 (X11; Linux x86_64)", false)).toBe("computer");
    renderStep(testStep("mobile", { group: "me", scope: "person" }));
    expect(await screen.findByRole("img", { name: "QR-Code, der diesen Schritt auf dem Handy öffnet" })).toBeTruthy();
    fireEvent.click(screen.getByRole("radio", { name: "iPhone" }));
    expect(screen.getByRole("complementary", { name: "So sieht es aus" }).textContent).toContain("Waldweihnacht");
  });
});
