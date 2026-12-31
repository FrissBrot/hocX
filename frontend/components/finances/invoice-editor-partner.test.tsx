import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { InvoiceRead } from "@/types/api";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...a: unknown[]) => fetchMock(...a), ApiError: class {} }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
vi.mock("@/components/finances/invoice-settings-modal", () => ({ InvoiceSettingsModal: () => null }));

import { InvoiceEditor } from "./invoice-editor";

const address = { name: "Familie Beispiel", street: "", building_number: "", postal_code: "", town: "", country: "CH" };
const draft: InvoiceRead = {
  id: "inv-1", book_id: "b", number: null, status: "draft", recipient: address, recipient_address_visible: false,
  recipient_has_address: false, creditor: { ...address, name: "Organisation Muster" }, account: "CH4431999123000889012", account_type: "qr_iban",
  currency: "CHF", total_rappen: 24_000, paid_rappen: 0, open_rappen: 24_000, issue_date: null, due_date: null, draft_issue_date: null,
  reference: null, reference_type: "QRR", message: null, event_id: null, reminder_level: 0, lines: [], payments: [], deliveries: [],
  recipient_kind: "partner_person", recipient_partner_id: "p-1", subject_user_id: "u-lena", subject_name: "Lena Beispiel",
} as unknown as InvoiceRead;

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockImplementation(async (url: unknown) => {
    const path = String(url);
    if (path.startsWith("/api/finance/payers")) {
      return { items: [{ member_id: "u-lena", member_name: "Lena Beispiel", status: "confirmed" }, { member_id: "u-x", member_name: "Vorschlag", status: "suggested" }] };
    }
    if (path.includes("ledger-accounts")) return { accounts: [] };
    if (path.includes("recipients")) return [];
    return null;
  });
});

describe("Rechnungs-Editor: Empfänger «Geschäftspartner» (1.19 Design Nr. 54)", () => {
  it("drei Wege, gewählter Partner mit «Partner öffnen», Adress-Warnung und «Betrifft Mitglied» nur aus bestätigten Zahlern", async () => {
    render(<InvoiceEditor bk={(p) => p} currency="CHF" invoice={draft} canWrite showPartners onCancel={vi.fn()} onSaved={vi.fn()} />);
    const ways = screen.getByRole("radiogroup", { name: "Empfängerweg" });
    expect(within(ways).getAllByRole("radio").map((r) => r.textContent)).toEqual(["Mitglied", "Geschäftspartner", "Adresse eingeben"]);
    expect(within(ways).getByRole("radio", { name: "Geschäftspartner" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getAllByRole("link", { name: "Partner öffnen" })[0]).toHaveAttribute("href", "/partners/p-1");
    expect(screen.getByText("Für den QR-Zahlteil fehlt die Adresse")).toBeInTheDocument();
    expect(await screen.findByText("Betrifft Mitglied")).toBeInTheDocument();
    expect(screen.getByText("Die Rechnung zählt zum Beitragsstand dieses Mitglieds.")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => String(url) === "/api/finance/payers?partner_id=p-1")).toBe(true);
  });

  it("ohne Recht «Geschäftspartner sehen» fehlt der Weg", () => {
    const member = { ...draft, recipient_kind: "member", recipient_partner_id: null, subject_user_id: null, subject_name: null } as InvoiceRead;
    render(<InvoiceEditor bk={(p) => p} currency="CHF" invoice={member} canWrite onCancel={vi.fn()} onSaved={vi.fn()} />);
    const ways = screen.getByRole("radiogroup", { name: "Empfängerweg" });
    expect(within(ways).queryByRole("radio", { name: "Geschäftspartner" })).toBeNull();
  });
});
