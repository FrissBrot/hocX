import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  ApiError: class extends Error {},
  LONG_RUNNING_TIMEOUT_MS: 1000,
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/finances/supplier-invoices",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));

import {
  blockingIssues, groupBySupplier, historyEntries, matchesDue, SupplierInvoicesView, takeoverSum,
} from "./supplier-invoices-view";
import type { PaymentTakeoverCheck, SupplierInvoice, SupplierInvoiceListItem, SupplierInvoiceListResponse } from "@/types/api";

const summary = { open_count: 0, open_rappen: 0, due_week_count: 0, due_week_rappen: 0, overdue_count: 0, overdue_rappen: 0,
  paid_year_count: 0, paid_year_rappen: 0, to_approve_count: 0 };

function item(over: Partial<SupplierInvoiceListItem>): SupplierInvoiceListItem {
  return { id: "i1", number: "LR-1", status: "open", partner_id: "p1", partner_name: "Beispiel Druck GmbH", supplier_reference: "2027-118",
    invoice_date: "2027-03-12", due_date: "2027-04-11", total_rappen: 48_000, open_rappen: 48_000, approved: true, in_payment_order: false,
    receipt_count: 1, ...over };
}

function list(over: Partial<SupplierInvoiceListResponse> = {}): SupplierInvoiceListResponse {
  return { items: [], summary, four_eyes: false, total: 0, filter_counts: {}, ...over };
}

function renderView(props: Partial<Parameters<typeof SupplierInvoicesView>[0]> = {}) {
  return render(
    <SupplierInvoicesView books={[]} initialList={list()} accounts={[]} currency="CHF" canWrite canSettings={false} {...props} />,
  );
}

describe("Offene Posten Kreditoren: Rechenhilfen (Rappen, unabhängig nachgerechnet)", () => {
  it("Fälligkeit «überfällig» und «diese Woche» wie die Kacheln", () => {
    const today = "2027-03-30";
    expect(matchesDue(item({ due_date: "2027-03-25" }), "overdue", today)).toBe(true);
    expect(matchesDue(item({ due_date: "2027-03-30" }), "overdue", today)).toBe(false);
    expect(matchesDue(item({ due_date: "2027-03-30" }), "week", today)).toBe(true);
    expect(matchesDue(item({ due_date: "2027-04-05" }), "week", today)).toBe(true);
    expect(matchesDue(item({ due_date: "2027-04-06" }), "week", today)).toBe(false);
    // bezahlt oder Entwurf zählt nie als fällig
    expect(matchesDue(item({ due_date: "2027-03-01", status: "paid" }), "overdue", today)).toBe(false);
    expect(matchesDue(item({ due_date: null }), "week", today)).toBe(false);
    expect(matchesDue(item({ status: "draft" }), "all", today)).toBe(true);
  });

  it("«Je Lieferant» summiert den offenen Betrag je Gruppe", () => {
    const rows = [
      item({ id: "a", partner_id: "p1", open_rappen: 48_000 }),
      item({ id: "b", partner_id: "p2", partner_name: "Muster Holzbau AG", open_rappen: 62_000 }),
      item({ id: "c", partner_id: "p1", open_rappen: 24_050 }),
    ];
    const groups = groupBySupplier(rows);
    expect(groups.map((g) => [g.key, g.items.map((i) => i.id), g.open])).toEqual([
      ["p1", ["a", "c"], 48_000 + 24_050],
      ["p2", ["b"], 62_000],
    ]);
    // Summe aller Gruppen = Summe aller Zeilen
    expect(groups.reduce((s, g) => s + g.open, 0)).toBe(134_050);
  });

  it("Übernahme: Summe nur der gewählten Zeilen ohne Auffälligkeit, offen minus Skonto", () => {
    const checks: PaymentTakeoverCheck[] = [
      { id: "a", number: "1", partner_name: "A", due_date: null, open_rappen: 48_000, discount_rappen: 0, issues: [] },
      { id: "b", number: "2", partner_name: "B", due_date: null, open_rappen: 62_000, discount_rappen: 1_240, issues: ["due_before_execution"] },
      { id: "c", number: "3", partner_name: "C", due_date: null, open_rappen: 24_000, discount_rappen: 0, issues: ["iban_missing"] },
    ];
    expect(blockingIssues(checks[1])).toEqual([]);
    expect(blockingIssues(checks[2])).toEqual(["iban_missing"]);
    // c ist gewählt, zählt aber wegen fehlender IBAN nicht: 48'000 + (62'000 - 1'240) = 108'760
    expect(takeoverSum(checks, new Set(["a", "b", "c"]))).toEqual({ count: 2, rappen: 108_760 });
    expect(takeoverSum(checks, new Set(["c"]))).toEqual({ count: 0, rappen: 0 });
  });

  it("Verlauf: Erfasst, im Auftrag, «Bezahlt» noch offen", () => {
    const t = (key: string, values?: Record<string, string | number>) => `${key}${values ? JSON.stringify(values) : ""}`;
    const invoice = {
      status: "open", captured_at: "2027-03-14T09:00:00Z", approved_at: "2027-03-14T09:00:00Z", cancelled_on: null, cancel_reason: null,
      payment_order: { id: "o1", title: "ZA-2027-007", status: "draft" }, payments: [],
    } as unknown as SupplierInvoice;
    const entries = historyEntries(invoice, t, (rp) => String(rp));
    expect(entries.map((e) => [e.key, e.tone, e.date ?? null])).toEqual([
      ["captured", "ok", "2027-03-14"],
      ["ordered", "run", null],
      ["paid", "skip", null],
    ]);
    expect(entries[1].title).toContain("ZA-2027-007");
  });
});

describe("Offene Posten Kreditoren: Zustände", () => {
  it("Fehler beim Laden: Banner mit «Nochmals laden»", async () => {
    fetchMock.mockReset();
    fetchMock.mockRejectedValue(new Error("down"));
    renderView({ loadFailed: true });
    expect(screen.getByText("Die Rechnungen liessen sich nicht laden. Versuche es nochmals.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Nochmals laden" })).toBeInTheDocument();
  });

  it("Leer: Hinweis mit Hauptaktion, keine Kacheln", async () => {
    fetchMock.mockReset();
    fetchMock.mockResolvedValue(list());
    renderView();
    expect(await screen.findByText("Keine offenen Lieferantenrechnungen")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Lieferantenrechnung erfassen" }).length).toBeGreaterThan(0);
    expect(screen.queryByText("Diese Woche fällig")).not.toBeInTheDocument();
  });

  it("Nur lesen: Hinweis, keine Auswahl und keine Erfassen-Aktion; Reiter zeigen Anzahl", async () => {
    const data = list({ items: [item({})], total: 1, filter_counts: { open: 5, in_order: 3, paid: 23, draft: 1, cancelled: 2, all: 36 },
      summary: { ...summary, open_count: 1, open_rappen: 48_000 } });
    fetchMock.mockReset();
    fetchMock.mockResolvedValue(data);
    renderView({ canWrite: false, initialList: data });
    expect(screen.getByText(/Nur Lesen\. Du siehst alle Lieferantenrechnungen/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Lieferantenrechnung erfassen" })).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /Im Zahlungsauftrag/ })).toHaveTextContent("3");
    expect(screen.getByRole("tab", { name: /Alle/ })).toHaveTextContent("36");
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
  });

  it("Auswahl zeigt Summe und «Auswahl aufheben»", async () => {
    const data = list({ items: [item({ id: "a" }), item({ id: "b", partner_name: "Muster Holzbau AG", open_rappen: 62_000, total_rappen: 62_000 })],
      total: 2, filter_counts: { open: 2, all: 2 } });
    fetchMock.mockReset();
    fetchMock.mockResolvedValue(data);
    renderView({ initialList: data });
    fireEvent.click(screen.getByRole("checkbox", { name: "Alle auswählen" }));
    const bar = await screen.findByRole("region", { name: "Auswahl" });
    // 480.00 + 620.00 = 1100.00
    expect(bar).toHaveTextContent(/2 gewählt · CHF 1.100\.00/);
    expect(screen.getByRole("button", { name: "Auswahl aufheben" })).toBeInTheDocument();
  });
});
