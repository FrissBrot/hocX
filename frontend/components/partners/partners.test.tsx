import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, stepUp, toast, confirm, push } = vi.hoisted(() => ({
  apiFetch: vi.fn(), stepUp: vi.fn(), toast: vi.fn(), confirm: vi.fn(), push: vi.fn(),
}));
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: apiFetch,
  requestStepUp: stepUp,
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, refresh: vi.fn() }) }));

import { MyInvoicesTable } from "@/components/invoices/my-invoices-view";
import { ApiError } from "@/lib/api/client";
import type { MyInvoice } from "@/types/api";

import { InvoiceSuggestionsModal } from "./invoice-suggestions-modal";
import { PartnerContactsCard } from "./partner-contacts-card";
import { PartnerDetail } from "./partner-detail";
import { PartnerFormModal } from "./partner-form-modal";
import { PartnerListView } from "./partner-list-view";
import type { PartnerAccess, PartnerListItem, PartnerRead, PartnerSummary } from "./partner-types";

const ACCESS: PartnerAccess = {
  manage: true, contactDetails: false, financeRead: false, financeManage: false, supplierRead: false,
  projects: false, participants: true, dataExport: false,
};

function item(extra: Partial<PartnerListItem>): PartnerListItem {
  return {
    id: "p-1", number: 42, kind: "organization", display_name: "Muster Holzbau AG", is_member: false, roles: ["customer", "supplier"],
    status: "active", anonymized: false, source: "manual", town: "Zürich", has_address: true, member_id: null, open_invoices: null, ...extra,
  };
}

function partner(extra: Partial<PartnerRead> = {}): PartnerRead {
  return {
    id: "11111111-1111-4111-8111-111111111111", number: 7, kind: "person", member_id: null, display_name: "Familie Beispiel",
    name: null, first_name: "Familie", last_name: "Beispiel", address_extra: null, street: null, building_number: null,
    postal_code: null, town: null, country: null, email: null, language: null, iban: null, note: null, roles: ["debtor"],
    source: "manual", status: "active", archived_at: null, anonymized_at: null, private_hidden: true, has_address: true,
    lock_version: 1, created_at: "2026-12-01T10:00:00Z", updated_at: "2026-12-02T10:00:00Z", ...extra,
  };
}

const SUMMARY: PartnerSummary = { invoices: null, supplier_invoices: null, projects: null, payer_links: null, can_delete: true, finance: null, suppliers: null };

describe("Geschäftspartner (1.19)", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    stepUp.mockReset();
    toast.mockReset();
    confirm.mockReset();
    push.mockReset();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("Liste: Firmen zeigen den Ort, Privatpersonen nur «Adresse vorhanden», Nummer mit P-", () => {
    render(
      <PartnerListView
        initial={{ total: 2, items: [item({}), item({ id: "p-2", number: 3, kind: "person", display_name: "Familie Beispiel", roles: ["debtor"], town: null })] }}
        access={ACCESS}
        payersVisible={false}
      />,
    );
    const rows = screen.getAllByTestId("partner-row");
    expect(rows[0]).toHaveTextContent("P-0042");
    expect(rows[0]).toHaveTextContent("Zürich");
    expect(rows[1]).toHaveTextContent("Adresse vorhanden ✓");
    expect(rows[1]).not.toHaveTextContent("Zürich");
    // Ohne Finanzrecht keine Spalte «Offene Rechnungen»
    expect(screen.queryByRole("columnheader", { name: "Offene Rechnungen" })).toBeNull();
  });

  it("Liste ohne Einträge: Leerzustand mit Erklärung", () => {
    render(<PartnerListView initial={{ total: 0, items: [] }} access={ACCESS} payersVisible={false} />);
    expect(screen.getByText("Noch keine Geschäftspartner")).toBeTruthy();
  });

  it("Neu: Dubletten-Hinweis sperrt das Anlegen, bis «Trotzdem anlegen» gewählt ist", async () => {
    vi.useFakeTimers();
    apiFetch.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/partners/similar")) return { items: [{ id: "p-9", number: 9, kind: "organization", display_name: "Muster Holzbau AG", town: "Zürich", status: "active" }] };
      return { ...partner({ id: "p-new", kind: "organization", display_name: "Muster Holzbau", private_hidden: false }) };
    });
    const saved = vi.fn();
    render(<PartnerFormModal open contactDetails={false} allowMember={false} onClose={vi.fn()} onSaved={saved} />);
    fireEvent.change(screen.getByRole("textbox", { name: "Name" }), { target: { value: "Muster Holzbau" } });
    await act(async () => { await vi.advanceTimersByTimeAsync(500); });
    vi.useRealTimers();
    const hint = await screen.findByTestId("partner-similar");
    expect(hint).toHaveTextContent("Muster Holzbau AG, Zürich");
    expect(screen.getByTestId("partner-form-submit")).toBeDisabled();
    expect(apiFetch.mock.calls[0][0]).toBe("/api/partners/similar");
    expect(JSON.parse(apiFetch.mock.calls[0][1].body)).toEqual({ name: "Muster Holzbau", postal_code: null });
    fireEvent.click(within(hint).getByRole("button", { name: "Trotzdem anlegen" }));
    fireEvent.click(screen.getByTestId("partner-form-submit"));
    await waitFor(() => expect(saved).toHaveBeenCalled());
    const post = apiFetch.mock.calls.find(([path, init]) => path === "/api/partners" && init?.method === "POST");
    expect(JSON.parse(post![1].body)).toMatchObject({ kind: "organization", name: "Muster Holzbau", roles: ["debtor"], country: "CH" });
  });

  it("Neu als Person ohne Kontaktdaten-Recht: Adressfelder gesperrt und nicht mitgeschickt", async () => {
    apiFetch.mockResolvedValue(partner());
    render(<PartnerFormModal open contactDetails={false} allowMember={false} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("radio", { name: "Person" }));
    expect(screen.getByText(/Privatadressen siehst du nur/)).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "Strasse" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Nachname"), { target: { value: "Beispiel" } });
    fireEvent.click(screen.getByTestId("partner-form-submit"));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/partners", expect.objectContaining({ method: "POST" })));
    const body = JSON.parse(apiFetch.mock.calls.find(([p, i]) => p === "/api/partners" && i?.method === "POST")![1].body);
    expect(body).not.toHaveProperty("street");
    expect(body).not.toHaveProperty("email");
  });

  it("Detail: Privatadresse ohne Recht gesperrt, mit Recht aber ohne Faktor Bestätigung per Step-up", async () => {
    apiFetch.mockResolvedValue([]);
    const { unmount } = render(<PartnerDetail initialPartner={partner()} initialSummary={SUMMARY} access={ACCESS} />);
    expect(screen.getByTestId("partner-address-locked")).toHaveTextContent("Adresse vorhanden ✓");
    unmount();

    stepUp.mockResolvedValue(true);
    apiFetch.mockImplementation(async (path: string) => (path.endsWith("/notes") || path.endsWith("/contacts") ? []
      : partner({ private_hidden: false, street: "Feldweg", building_number: "3", postal_code: "3000", town: "Bern" })));
    render(<PartnerDetail initialPartner={partner()} initialSummary={SUMMARY} access={{ ...ACCESS, contactDetails: true }} />);
    fireEvent.click(within(screen.getByTestId("partner-address-mfa")).getByRole("button", { name: "Mit zweitem Faktor bestätigen" }));
    expect(await screen.findByText("3000 Bern")).toBeTruthy();
  });

  it("Detail: Mahnsperre setzen schickt Grund und Datum an die Partner-Route", async () => {
    apiFetch.mockImplementation(async (path: string) => {
      if (path.endsWith("/reminder-block")) return { reason: "Ratenzahlung", until: null };
      if (path.endsWith("/notes") || path.endsWith("/contacts")) return [];
      return { items: [] };
    });
    const summary: PartnerSummary = {
      ...SUMMARY, invoices: 1, can_delete: false,
      finance: { invoices: [], invoice_total: 0, open_count: 0, open_rappen: 0, currency: "CHF", credits: [], credit_rappen: 0, reminder_block_reason: null, reminder_block_until: null },
    };
    render(<PartnerDetail initialPartner={partner({ private_hidden: false })} initialSummary={summary} access={{ ...ACCESS, financeRead: true, financeManage: true }} />);
    const card = screen.getByTestId("partner-reminder-block");
    fireEvent.click(within(card).getByRole("button", { name: "Mahnsperre setzen" }));
    fireEvent.change(within(card).getByRole("textbox", { name: /^Grund/ }), { target: { value: "Ratenzahlung" } });
    fireEvent.click(within(card).getByTestId("partner-reminder-block-save"));
    expect(await within(card).findByText(/Grund: Ratenzahlung/)).toBeTruthy();
    expect(apiFetch).toHaveBeenCalledWith(
      `/api/finance/partners/${partner().id}/reminder-block`,
      expect.objectContaining({ method: "PUT", body: JSON.stringify({ reason: "Ratenzahlung", until: null }) }),
    );
  });

  it("Archivieren gesperrt bei bestätigter Zahler-Zuordnung (409) zeigt den Grund", async () => {
    apiFetch.mockImplementation(async (path: string, init?: { method?: string }) => {
      if (path.endsWith("/archive") && init?.method === "POST") throw new ApiError("x", "conflict", 409, { code: "partner_payer_links_active" });
      if (path.endsWith("/notes") || path.endsWith("/contacts")) return [];
      return { items: [] };
    });
    render(<PartnerDetail initialPartner={partner({ private_hidden: false })} initialSummary={SUMMARY} access={ACCESS} />);
    fireEvent.click(screen.getByRole("button", { name: "Weitere Aktionen" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Archivieren" }));
    fireEvent.click(await screen.findByTestId("partner-archive-confirm"));
    expect(await screen.findByText(/Beende zuerst die Zahler-Zuordnung/)).toBeTruthy();
  });

  it("Meine Rechnungen: fremdbezahlte Rechnungen nur im Abschnitt «Wird für dich bezahlt», ohne Betrag", () => {
    const invoices: MyInvoice[] = [
      { id: "i-1", number: null, status: "paid", currency: "CHF", total_rappen: null, open_rappen: null, issue_date: "2027-01-10", due_date: null, paid_on: null, concerns_only: true },
    ];
    render(<MyInvoicesTable invoices={invoices} />);
    const section = screen.getByTestId("my-invoices-paid-for");
    expect(section).toHaveTextContent("Wird für dich bezahlt");
    expect(section).toHaveTextContent("Rechnung vom 10.01.2027");
    expect(screen.getByText("Du hast keine eigenen Rechnungen.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "QR-Rechnung (PDF)" })).toBeNull();
  });
});

describe("Kundenakte und Übernahme aus Rechnungen (1.19)", () => {
  beforeEach(() => { apiFetch.mockReset(); toast.mockReset(); confirm.mockReset(); });

  it("Ansprechperson anlegen schickt die Felder und lädt neu", async () => {
    apiFetch.mockResolvedValueOnce([]).mockResolvedValueOnce({}).mockResolvedValueOnce([
      { id: "c-1", first_name: "Lea", last_name: "Muster", function: "Bauleitung", email: null, phone: null, is_primary: true, note: null,
        archived_at: null, anonymized_at: null, lock_version: 1, created_at: "2026-12-01T10:00:00Z", updated_at: "2026-12-01T10:00:00Z" },
    ]);
    render(<PartnerContactsCard partnerId="p-1" canWrite />);
    expect(await screen.findByText("Noch keine Ansprechperson.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Ansprechperson hinzufügen" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Nachname" }), { target: { value: "Muster" } });
    fireEvent.click(screen.getByTestId("partner-contact-submit"));
    expect(await screen.findByText("Hauptkontakt")).toBeTruthy();
    const post = apiFetch.mock.calls.find(([, init]) => init?.method === "POST");
    expect(post![0]).toBe("/api/partners/p-1/contacts");
    expect(JSON.parse(post![1].body)).toMatchObject({ last_name: "Muster", is_primary: false });
  });

  it("Vorschläge: ähnliche nicht vorgewählt, ohne Recht kein Übernehmen und Adresse geschützt", async () => {
    apiFetch.mockResolvedValueOnce({
      can_adopt: false,
      items: [
        { key: "a".repeat(64), name: "Familie Beispiel", variants: [], count: 3, last_issue_date: "2026-11-12", has_address: true, address_hidden: true,
          street: null, postal_code: null, town: null, similar_id: null, similar_name: null },
      ],
    });
    render(<InvoiceSuggestionsModal onClose={vi.fn()} onAdopted={vi.fn()} />);
    const row = await screen.findByTestId("partner-suggestion");
    expect(row).toHaveTextContent("Adresse vorhanden ✓");
    expect(row).toHaveTextContent("3 Rechnungen, zuletzt 12.11.2026");
    expect(within(row).getByRole("checkbox")).toBeDisabled();
    expect(screen.queryByTestId("suggestions-adopt")).toBeNull();
  });
});
