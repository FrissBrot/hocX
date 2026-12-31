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
import { MemberBillingCard } from "./member-billing-card";
import { PartnerContactsPanel } from "./partner-contacts-card";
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

  it("Liste: Firmen zeigen den Ort, Privatpersonen nur «geschützt», Nummer mit P-", () => {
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
    expect(rows[1]).toHaveTextContent("geschützt");
    expect(rows[1]).not.toHaveTextContent("Zürich");
    // Art unter dem Namen, «von Hand» ohne Badge
    expect(rows[0]).toHaveTextContent("Firma");
    expect(rows[0]).toHaveTextContent("von Hand");
    expect(screen.getByText(/Das Ansehen wird protokolliert/)).toBeTruthy();
    expect(screen.getByText("2 von 2 Geschäftspartnern")).toBeTruthy();
    // Ohne Finanzrecht keine Spalte «Offene Rechnungen»
    expect(screen.queryByRole("columnheader", { name: "Offene Rechnungen" })).toBeNull();
  });

  it("Liste: Rollen-Reiter mit Anzahl, archivierte Zeile gedämpft mit Badge", () => {
    render(
      <PartnerListView
        initial={{ total: 1, items: [item({ status: "archived" })], role_counts: { all: 38, debtor: 21, creditor: 9, customer: 6, supplier: 11 } }}
        access={ACCESS}
        payersVisible={false}
      />,
    );
    const tabs = screen.getByRole("tablist", { name: "Nach Rolle filtern" });
    expect(within(tabs).getByRole("tab", { name: /Debitoren\s*21/ })).toBeTruthy();
    expect(within(tabs).getByRole("tab", { name: /Lieferanten\s*11/ })).toBeTruthy();
    const row = screen.getByTestId("partner-row");
    expect(row.className).toContain("partner-row-dim");
    expect(row).toHaveTextContent("Archiviert");
  });

  it("Liste: Suche ohne Treffer zeigt Leerzustand mit Filter zurücksetzen, Ladefehler mit «Nochmals laden»", async () => {
    vi.useFakeTimers();
    apiFetch.mockResolvedValue({ total: 0, items: [], role_counts: { all: 0 } });
    render(<PartnerListView initial={{ total: 1, items: [item({})] }} access={{ ...ACCESS, manage: false }} payersVisible={false} />);
    fireEvent.change(screen.getByPlaceholderText("Name, Nummer oder Ort"), { target: { value: "Schreinerei" } });
    await act(async () => { await vi.advanceTimersByTimeAsync(400); });
    vi.useRealTimers();
    expect(await screen.findByText("Kein Geschäftspartner passt")).toBeTruthy();
    expect(screen.getByText("Mit der Suche «Schreinerei» gibt es keinen Treffer.")).toBeTruthy();
    expect(apiFetch.mock.calls.at(-1)![0]).toContain("q=Schreinerei");

    apiFetch.mockRejectedValue(new Error("offline"));
    fireEvent.click(screen.getByRole("button", { name: "Filter zurücksetzen" }));
    const banner = await screen.findByTestId("partners-load-error", undefined, { timeout: 2000 });
    expect(banner).toHaveTextContent("Die Geschäftspartner liessen sich nicht laden");
    apiFetch.mockResolvedValue({ total: 1, items: [item({})] });
    fireEvent.click(within(banner).getByRole("button", { name: "Nochmals laden" }));
    expect(await screen.findByTestId("partner-row")).toBeTruthy();
  });

  it("Liste ohne Einträge: Leerzustand mit Erklärung", () => {
    render(<PartnerListView initial={{ total: 0, items: [] }} access={ACCESS} payersVisible={false} />);
    expect(screen.getByText("Noch keine Geschäftspartner")).toBeTruthy();
  });

  it("Neu: Dubletten-Hinweis sperrt nicht, «Trotzdem anlegen» speichert direkt", async () => {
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
    expect(hint).toHaveTextContent("Muster Holzbau AG, Zürich (P-0009)");
    expect(screen.getByTestId("partner-form-submit")).toBeEnabled();
    expect(apiFetch.mock.calls[0][0]).toBe("/api/partners/similar");
    expect(JSON.parse(apiFetch.mock.calls[0][1].body)).toEqual({ name: "Muster Holzbau", postal_code: null });
    fireEvent.click(within(hint).getByRole("button", { name: "Trotzdem anlegen" }));
    await waitFor(() => expect(saved).toHaveBeenCalled());
    expect(toast).toHaveBeenCalledWith("Muster Holzbau gespeichert", "success");
    const post = apiFetch.mock.calls.find(([path, init]) => path === "/api/partners" && init?.method === "POST");
    expect(JSON.parse(post![1].body)).toMatchObject({ kind: "organization", name: "Muster Holzbau", roles: ["debtor"], country: "CH" });
  });

  it("Neu als Person ohne Kontaktdaten-Recht: Adressfelder gesperrt und nicht mitgeschickt", async () => {
    apiFetch.mockResolvedValue(partner());
    render(<PartnerFormModal open contactDetails={false} allowMember={false} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("radio", { name: "Person" }));
    expect(screen.getByText("Adressfelder gesperrt")).toBeTruthy();
    expect(screen.getAllByText(/Privatadressen ändern geht nur/).length).toBeGreaterThan(0);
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
    const blocked = await screen.findByTestId("partner-archive-blocked");
    expect(blocked).toHaveTextContent("Zuerst die Zahler-Zuordnung beenden");
    expect(blocked).toHaveTextContent("Familie Beispiel zahlt noch bestätigt für Mitglieder.");
    expect(within(blocked).getByRole("link", { name: "Zuordnung öffnen" })).toBeTruthy();
  });

  it("Kundenakte: Reiter mit Anzahl, Hauptkontakt in der Übersicht, Verlauf mit Ansicht Notizen/Ereignisse", async () => {
    const lea = { id: "c-1", first_name: "Lea", last_name: "Muster", function: "Bauleitung", email: "lea@example.org", phone: "+41 00 000 00 01",
      is_primary: true, note: null, archived_at: null, anonymized_at: null, lock_version: 1, created_at: "2026-12-01T10:00:00Z", updated_at: "2026-12-01T10:00:00Z" };
    apiFetch.mockImplementation(async (path: string) => {
      if (path.endsWith("/contacts")) return [lea];
      if (path.endsWith("/notes")) return [{ id: "n-1", body: "Wünscht Rechnungen monatlich.", created_at: "2027-03-31T09:00:00Z", author: "Timo Weber", own: true }];
      return { items: [] };
    });
    const summary: PartnerSummary = {
      ...SUMMARY, invoices: 1,
      finance: { invoices: [{ id: "i-1", number: "RE-2027-0031", status: "issued", book_id: null, book_name: null, currency: "CHF", total_rappen: 328625,
        open_rappen: 328625, issue_date: "2027-03-30", due_date: "2099-04-30" }], invoice_total: 1, open_count: 1, open_rappen: 328625, currency: "CHF",
        credits: [], credit_rappen: 0, reminder_block_reason: null, reminder_block_until: null },
    };
    render(<PartnerDetail initialPartner={partner({ kind: "organization", name: "Muster Holzbau AG", display_name: "Muster Holzbau AG", private_hidden: false, town: "Zürich", postal_code: "8000" })}
      initialSummary={summary} access={{ ...ACCESS, financeRead: true }} />);
    expect(await screen.findByRole("tab", { name: /Ansprechpersonen\s*1/ })).toBeTruthy();
    expect(screen.getByRole("tab", { name: /Rechnungen\s*1/ })).toBeTruthy();
    expect(await within(await screen.findByTestId("partner-primary-contact")).findByText("Lea Muster")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Lea Muster anrufen" })).toHaveAttribute("href", "tel:+41000000001");
    expect(screen.getByText("Firma · 8000 Zürich · von Hand erfasst am 01.12.2026")).toBeTruthy();
    // Zuletzt: neuste Einträge, Link in den Verlauf
    const recent = await screen.findByTestId("partner-recent");
    expect(recent).toHaveTextContent("Notiz von Timo Weber");
    fireEvent.click(within(recent).getByRole("button", { name: "Verlauf" }));
    const history = await screen.findByTestId("partner-history");
    expect(within(history).getAllByTestId("partner-history-entry")).toHaveLength(2);
    fireEvent.click(within(history).getByRole("radio", { name: "Ereignisse" }));
    expect(within(history).getAllByTestId("partner-history-entry")).toHaveLength(1);
    expect(history).toHaveTextContent("Rechnung RE-2027-0031 ausgestellt");
    expect(history).toHaveTextContent("Notizen gehen nie an den Assistenten");
    fireEvent.click(screen.getByRole("tab", { name: /Ansprechpersonen/ }));
    const contacts = await screen.findByTestId("partner-contacts");
    expect(within(contacts).getAllByTestId("partner-contact")[0]).toHaveTextContent("Bauleitung");
  });

  it("Detail: archiviert mit «Wiederherstellen» im Kopf, anonymisiert mit Hinweis zur Aufbewahrung", () => {
    apiFetch.mockResolvedValue([]);
    const { unmount } = render(<PartnerDetail initialPartner={partner({ private_hidden: false, status: "archived", archived_at: "2027-02-04T10:00:00Z" })} initialSummary={SUMMARY} access={ACCESS} />);
    expect(screen.getByText("Archiviert am 04.02.2027")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Wiederherstellen" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Bearbeiten" })).toBeNull();
    unmount();
    render(<PartnerDetail initialPartner={partner({ private_hidden: false, anonymized_at: "2027-03-01T10:00:00Z", display_name: "x" })} initialSummary={SUMMARY} access={ACCESS} />);
    expect(screen.getByRole("heading", { level: 1, name: "Anonymisierter Partner" })).toBeTruthy();
    expect(screen.getByText(/solange die Aufbewahrungsfrist läuft/)).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "Verlauf" })).toBeNull();
  });

  it("Meine Rechnungen: fremdbezahlte Rechnungen nur im Abschnitt «Wird für dich bezahlt», ohne Betrag", () => {
    const invoices: MyInvoice[] = [
      { id: "i-1", number: null, status: "paid", currency: "CHF", total_rappen: null, open_rappen: null, issue_date: "2027-01-10", due_date: null, paid_on: null, concerns_only: true },
    ];
    render(<MyInvoicesTable invoices={invoices} />);
    const section = screen.getByTestId("my-invoices-paid-for");
    expect(section).toHaveTextContent("Wird für dich bezahlt");
    expect(section).toHaveTextContent("Rechnung vom 10.01.2027");
    // Nur fremdbezahlt (Mockup 57): der Abschnitt steht allein, ohne «Du hast keine Rechnungen»
    expect(screen.queryByText("Du hast keine Rechnungen")).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByRole("button", { name: "QR-Rechnung (PDF)" })).toBeNull();
  });

  it("Meine Rechnungen: Bezeichnung statt nur Nummer, ganz leer mit Erklärung, Ladefehler mit «Nochmals laden»", () => {
    const own: MyInvoice = { id: "i-2", number: "R-2027-0051", status: "issued", currency: "CHF", total_rappen: 6000, open_rappen: 6000,
      issue_date: "2027-04-01", due_date: "2099-04-30", paid_on: null, label: "Kursbeitrag Leiterkurs 2027" };
    const paidFor: MyInvoice = { id: "i-3", number: null, status: "paid", currency: "CHF", total_rappen: null, open_rappen: null,
      issue_date: "2027-01-10", due_date: null, paid_on: null, concerns_only: true, label: "Mitgliederbeitrag 2027" };
    const { unmount } = render(<MyInvoicesTable invoices={[own, paidFor]} />);
    const rows = screen.getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Kursbeitrag Leiterkurs 2027");
    expect(rows[1]).toHaveTextContent("R-2027-0051");
    expect(screen.getByTestId("my-invoices-paid-for")).toHaveTextContent("Mitgliederbeitrag 2027");
    unmount();
    const { unmount: second } = render(<MyInvoicesTable invoices={[]} />);
    expect(screen.getByText("Du hast keine Rechnungen")).toBeTruthy();
    second();
    render(<MyInvoicesTable invoices={[]} failed />);
    const error = screen.getByTestId("my-invoices-error");
    expect(error).toHaveTextContent("Deine Rechnungen liessen sich nicht laden");
    expect(within(error).getByRole("button", { name: "Nochmals laden" })).toBeTruthy();
    expect(screen.queryByText("Du hast keine Rechnungen")).toBeNull();
  });

  it("Personenseite: Beiträge und Rechnungen mit Zahler-Zeile, Rechnung an den Zahler und offener Summe", async () => {
    apiFetch.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/finance/payers")) {
        return { items: [{ id: "l-1", member_id: "m-1", member_name: "Lena Beispiel", partner_id: "p-1", partner_number: 41, partner_name: "Familie Beispiel",
          status: "confirmed", source: "manual", valid_from: "2027-01-01", valid_to: null, confirmed_at: null, lock_version: 1 }] };
      }
      return { currency: "CHF", open_rappen: 24000, items: [
        { id: "i-1", book_id: null, number: "R-2027-0042", label: "Lagerbeitrag Sommerlager 2027", status: "issued", currency: "CHF", total_rappen: 24000,
          open_rappen: 24000, issue_date: "2027-03-01", due_date: "2099-04-01", paid_on: null, to_payer: true, payer_name: "Familie Beispiel" },
        { id: "i-2", book_id: null, number: "R-2027-0012", label: "Mitgliederbeitrag 2027", status: "paid", currency: "CHF", total_rappen: 8000,
          open_rappen: 0, issue_date: "2027-01-10", due_date: "2027-02-10", paid_on: "2027-01-14", to_payer: true, payer_name: "Familie Beispiel" },
      ] };
    });
    render(<MemberBillingCard member={{ id: "m-1", name: "Lena Beispiel" }} payerRead payerWrite={false} />);
    const line = await screen.findByTestId("person-payer-line");
    await waitFor(() => expect(line).toHaveTextContent("Familie Beispiel"));
    expect(line).toHaveTextContent("bestätigt, seit 01.01.2027");
    const fees = await screen.findByTestId("person-fee-invoices");
    expect(fees).toHaveTextContent("Lagerbeitrag Sommerlager 2027");
    expect(fees).toHaveTextContent("R-2027-0042 · an Familie Beispiel");
    expect(fees).toHaveTextContent("am 14.01.2027");
    expect(screen.getByText("Offen gesamt:").parentElement).toHaveTextContent("240.00");
    expect(apiFetch).toHaveBeenCalledWith("/api/finance/members/m-1/invoices");
  });

  it("Personenseite ohne Zahler-Recht: Karte nur mit Beiträgen; leer mit Erklärung", async () => {
    apiFetch.mockResolvedValue({ currency: "CHF", open_rappen: 0, items: [] });
    render(<MemberBillingCard member={{ id: "m-1", name: "Lena Beispiel" }} payerRead={false} payerWrite={false} />);
    expect(await screen.findByText("Für diese Person gibt es keine Beiträge")).toBeTruthy();
    expect(screen.queryByTestId("person-payer-line")).toBeNull();
  });
});

describe("Kundenakte und Übernahme aus Rechnungen (1.19)", () => {
  beforeEach(() => { apiFetch.mockReset(); toast.mockReset(); confirm.mockReset(); });

  it("Ansprechperson anlegen schickt die Felder und lädt neu; leer mit Erklärung", async () => {
    apiFetch.mockResolvedValueOnce({});
    const reload = vi.fn();
    render(<PartnerContactsPanel partnerId="p-1" partnerName="Muster Holzbau AG" items={[]} failed={false} onReload={reload} canWrite canExport={false} />);
    expect(screen.getByText("Noch keine Ansprechperson")).toBeTruthy();
    expect(screen.getByText("Erfasse, mit wem du bei Muster Holzbau AG sprichst.")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Ansprechperson hinzufügen" })[0]);
    expect(screen.getByRole("dialog", { name: "Ansprechperson" })).toBeTruthy();
    fireEvent.change(screen.getByRole("textbox", { name: "Nachname" }), { target: { value: "Muster" } });
    fireEvent.click(screen.getByTestId("partner-contact-submit"));
    await waitFor(() => expect(reload).toHaveBeenCalled());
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
