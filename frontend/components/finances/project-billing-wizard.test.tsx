import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { loadMessages as loadCatalog } from "@/i18n/load-messages";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ProjectBillingCandidates, ProjectBillingPreview } from "@/types/api";

vi.mock("next-intl", async (importOriginal) => {
  const actual = await importOriginal<typeof import("next-intl")>();
  const path = await import("node:path");
  const messages = loadCatalog(path.join(process.cwd(), "messages"), "de");
  const cache = new Map<string, ReturnType<typeof actual.createTranslator>>();
  return {
    ...actual,
    useLocale: () => "de",
    useTranslations: (namespace?: string) => {
      const key = namespace ?? "";
      if (!cache.has(key)) cache.set(key, actual.createTranslator({ locale: "de", messages, namespace }));
      return cache.get(key);
    },
  };
});

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...a: unknown[]) => fetchMock(...a), ApiError: class {} }));

import { ProjectBillingWizard } from "./project-billing-wizard";
import { ProjectChargeDialog } from "./project-charge-dialog";

const project = { id: "p1", number: 14, title: "Umbau Musterstrasse 12", status: "active" };
const account = { id: "acc", number: "3400", name: "Dienstleistungen", kind: "income", is_group: false, is_archived: false } as never;

function candidates(overrides: Partial<ProjectBillingCandidates> = {}): ProjectBillingCandidates {
  return {
    project_id: "p1", until: null, details_visible: true, has_partner: true,
    groups: [{ activity_id: "a1", activity_name: "Montage", rate_rappen: 12000, minutes: 860, rounded_minutes: 870, amount_rappen: 174000, entry_ids: ["e1", "e2"] }],
    entries: [
      { id: "e1", work_date: "2027-03-15", activity_id: "a1", minutes: 145, rounded_minutes: 150, rounding_unit: 15, person_name: "Anna Beispiel", description: "Rahmen", selectable: true, reason: null, invoice_id: null },
      { id: "e2", work_date: "2027-03-16", activity_id: "a1", minutes: 715, rounded_minutes: 720, rounding_unit: 15, person_name: "Anna Beispiel", description: "Fenster", selectable: true, reason: null, invoice_id: null },
      { id: "e3", work_date: "2027-03-19", activity_id: "a1", minutes: 240, rounded_minutes: 240, rounding_unit: 15, person_name: "Beat Beispiel", description: null, selectable: false, reason: "waiting", invoice_id: null },
    ],
    blocked: [{ reason: "waiting", entries: 1, minutes: 240 }],
    charges: [
      { id: "c1", kind: "material", charge_date: "2027-03-24", description: "Befestigungsmaterial", quantity_hundredths: 2400, unit: "piece", unit_rappen: 350, amount_rappen: 8400, vat_code: null, billable: true, state: "open", invoice_id: null, invoice_number: null, lock_version: 1 },
      { id: "c2", kind: "material", charge_date: "2027-03-18", description: "Dichtungsband", quantity_hundredths: 400, unit: "piece", unit_rappen: 2100, amount_rappen: 8400, vat_code: null, billable: true, state: "draft", invoice_id: "i9", invoice_number: null, lock_version: 1 },
    ],
    ...overrides,
  };
}

const preview: ProjectBillingPreview = {
  preview_hash: "a".repeat(64), recipient_name: "Muster Holzbau AG", recipient_has_address: false,
  lines: [{ description: "Montage", source: "time", quantity_hundredths: 1450, unit_rappen: 12000, amount_rappen: 174000, vat_code: null, vat_rate_bp: null, minutes: 870, entries: 2 }],
  net_rappen: 174000, vat_rappen: null, vat_breakdown: null, rounding_rappen: 0, total_rappen: 174000, minutes_recorded: 860, minutes_billed: 870, rounding_unit: 15,
};

function route(map: Record<string, unknown>) {
  fetchMock.mockImplementation((url?: string) => {
    if (typeof url !== "string") return Promise.resolve(null);
    for (const [prefix, value] of Object.entries(map)) {
      if (url.startsWith(prefix)) return value instanceof Error ? Promise.reject(value) : Promise.resolve(value);
    }
    return Promise.resolve(null);
  });
}

function renderWizard() {
  return render(<ProjectBillingWizard project={project} bookQ={null} currency="CHF" settings={null} incomeAccounts={[account]} onClose={vi.fn()} onCreated={vi.fn()} />);
}

beforeEach(() => fetchMock.mockReset());

describe("ProjectBillingWizard (Mockup «Verrechnen»)", () => {
  it("zeigt Schritt 1 mit Total exkl. MWST, gedämpften Einträgen und gesperrter Position", async () => {
    route({ "/api/projects/p1/billing/candidates": candidates(), "/api/projects/p1": { partner: { id: "bp1", number: 1, display_name: "Muster Holzbau AG" } } });
    renderWizard();
    // 1'740.00 + 84.00 = 1'824.00 (die Position im Entwurf zählt nicht)
    expect(await screen.findByText(/Total CHF 1.824\.00/)).toBeTruthy();
    expect(screen.getByText("exkl. MWST")).toBeTruthy();
    expect(screen.getByText("schon in einem Entwurf")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Einträge zeigen" }));
    expect(screen.getByText("noch nicht freigegeben")).toBeTruthy();
    expect((screen.getByRole("checkbox", { name: "Eintrag vom 19.03.2027 auswählen" }) as HTMLInputElement).disabled).toBe(true);
    // Teilauswahl: nur 2.50 h × 120.00 = 300.00 + 84.00
    fireEvent.click(screen.getByRole("checkbox", { name: "Eintrag vom 16.03.2027 auswählen" }));
    expect(screen.getByText(/Total CHF 384\.00/)).toBeTruthy();
  });

  it("leerer Zustand: nichts zu verrechnen mit Weg zu den Freigaben", async () => {
    route({ "/api/projects/p1/billing/candidates": candidates({ groups: [], charges: [] }), "/api/projects/p1": { partner: null } });
    renderWizard();
    expect(await screen.findByText("Nichts zu verrechnen")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Zu den Freigaben" }).getAttribute("href")).toBe("/time/approvals");
  });

  it("ohne Kunde: Banner mit «Kunde wählen», Weiter gesperrt", async () => {
    route({ "/api/projects/p1/billing/candidates": candidates({ has_partner: false }), "/api/projects/p1": { partner: null } });
    renderWizard();
    expect(await screen.findByText("Dem Projekt fehlt ein Kunde")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Weiter zur Vorschau" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("mehr als 200 Positionen: Warnung in Schritt 1", async () => {
    route({
      "/api/projects/p1/billing/candidates": candidates(), "/api/projects/p1/billing/preview": Object.assign(new Error("x"), { status: 422, detail: { code: "billing_too_many_lines" } }),
      "/api/projects/p1": { partner: null },
    });
    renderWizard();
    fireEvent.click(await screen.findByRole("button", { name: "Weiter zur Vorschau" }));
    expect(await screen.findByText("Mehr als 200 Positionen")).toBeTruthy();
  });

  it("Vorschau: unvollständige Adresse, Fälligkeit, veraltete Vorschau beim Erstellen", async () => {
    route({
      "/api/projects/p1/billing/candidates": candidates(), "/api/projects/p1/billing/preview": preview,
      "/api/projects/p1/billing/drafts": Object.assign(new Error("x"), { status: 409, detail: { code: "billing_preview_stale" } }),
      "/api/projects/p1": { partner: { id: "bp1", number: 1, display_name: "Muster Holzbau AG" } },
    });
    renderWizard();
    fireEvent.click(await screen.findByRole("button", { name: "Weiter zur Vorschau" }));
    expect(await screen.findByText("Die Adresse von Muster Holzbau AG ist unvollständig")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Partner ergänzen" }).getAttribute("href")).toBe("/partners/bp1");
    expect(screen.getByText("30 Tage nach Rechnungsdatum")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Entwurf erstellen" }));
    expect(await screen.findByText("Vorschau veraltet")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Neu laden" })).toBeTruthy();
  });

  it("schon in anderem Entwurf: Anzahl und «Auswahl neu laden»", async () => {
    route({
      "/api/projects/p1/billing/candidates": candidates(), "/api/projects/p1/billing/preview": { ...preview, recipient_has_address: true },
      "/api/projects/p1/billing/drafts": Object.assign(new Error("x"), { status: 409, detail: { code: "billing_selection_taken", params: { count: 3 } } }),
      "/api/projects/p1": { partner: null },
    });
    renderWizard();
    fireEvent.click(await screen.findByRole("button", { name: "Weiter zur Vorschau" }));
    fireEvent.click(await screen.findByRole("button", { name: "Entwurf erstellen" }));
    expect(await screen.findByText("3 Leistungen sind inzwischen in einem anderen Entwurf")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Auswahl neu laden" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Weiter zur Vorschau" })).toBeTruthy());
  });
});

describe("ProjectChargeDialog (Mockup «Position von Hand»)", () => {
  it("rechnet Menge × Einzelpreis gesperrt und meldet Menge 0 am Feld", () => {
    render(<ProjectChargeDialog project={project} charge={null} currency="CHF" settings={null} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Menge"), { target: { value: "24" } });
    fireEvent.change(screen.getByLabelText("Einzelpreis (CHF)"), { target: { value: "3.50" } });
    // 24 × 3.50 = 84.00
    expect(screen.getByText(/84\.00/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Menge"), { target: { value: "0" } });
    expect(screen.getByText("Die Menge muss grösser als 0 sein")).toBeTruthy();
    expect(screen.getByLabelText("Menge").getAttribute("aria-invalid")).toBe("true");
  });

  it("Pauschale: Betrag direkt, gespeichert als Menge 1 × Betrag", async () => {
    fetchMock.mockResolvedValue({});
    const onSaved = vi.fn();
    render(<ProjectChargeDialog project={project} charge={null} currency="CHF" settings={null} onClose={vi.fn()} onSaved={onSaved} />);
    fireEvent.click(screen.getByRole("radio", { name: "Pauschale" }));
    fireEvent.change(screen.getByLabelText("Text"), { target: { value: "Pauschale Abnahme" } });
    fireEvent.change(screen.getByLabelText("Betrag (CHF)"), { target: { value: "450.00" } });
    fireEvent.click(screen.getByRole("button", { name: "Position speichern" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const body = JSON.parse(fetchMock.mock.calls[0][1].body);
    expect(body).toMatchObject({ kind: "flat", quantity_hundredths: 100, unit: "flat", unit_rappen: 45000 });
  });
});
