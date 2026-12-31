import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  ApiError: class extends Error {},
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/finances/payment-orders",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));

import { PaymentOrdersView } from "./payment-orders-view";
import type { PaymentOrderLine, PaymentOrderRead } from "@/types/api";

function line(over: Partial<PaymentOrderLine>): PaymentOrderLine {
  return { id: "l1", position: 1, creditor_name: "Beispiel Druck GmbH", creditor_street: null, creditor_building: null, creditor_postal_code: "6003",
    creditor_town: "Luzern", creditor_country: "CH", creditor_iban: "CH5604835012345678009", amount_rappen: 48_000, reference_type: "NON",
    reference: null, message: null, ...over };
}

const order: PaymentOrderRead = {
  id: "o1", book_id: "b1", title: "ZA-2027-008", debtor_name: "Organisation Muster", debtor_iban: "CH9300762011623852957", account_id: "a1",
  execution_date: "2027-04-09", currency: "CHF", status: "draft", exported_at: null, total_rappen: 56_640, line_count: 2,
  lines: [
    line({ id: "l1", supplier_invoice_id: "si1", supplier_invoice_number: "2027-118" }),
    line({ id: "l2", creditor_name: "Anna Muster", amount_rappen: 8_640, message: "Spesen Leiterkurs" }),
  ],
};

async function openEditor(next: PaymentOrderRead) {
  fetchMock.mockReset();
  fetchMock.mockResolvedValue(next);
  render(
    <PaymentOrdersView books={[]} accounts={[{ id: "a1", name: "1020 Raiffeisen-Konto" } as never]} currency="CHF" canWrite
      initialList={{ orders: [{ id: "o1", title: next.title, status: next.status, execution_date: next.execution_date, exported_at: next.exported_at,
        total_rappen: next.total_rappen, line_count: next.line_count }] }} />,
  );
  fireEvent.click(screen.getByRole("button", { name: next.title }));
  return screen.findByRole("heading", { level: 1, name: /ZA-2027-008/ });
}

describe("Zahlungsauftrag (Design 1.19)", () => {
  it("zeigt Ausführung mit Konto, Herkunft je Zeile, Summenzeile und die Wege zum Hinzufügen", async () => {
    await openEditor(order);
    expect(screen.getByText("Ausführung am 09.04.2027 · 1020 Raiffeisen-Konto")).toBeInTheDocument();
    expect(screen.getByText("aus Lieferantenrechnung")).toBeInTheDocument();
    expect(screen.getByText("von Hand")).toBeInTheDocument();
    expect(screen.getByText("Rechnung 2027-118")).toBeInTheDocument();
    expect(screen.getByText("Spesen Leiterkurs")).toBeInTheDocument();
    // Summe unabhängig: 480.00 + 86.40 = 566.40
    const sum = screen.getByText("2 Zahlungen").parentElement as HTMLElement;
    expect(within(sum).getByText(/566\.40/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Rechnung öffnen" })).toHaveAttribute("href", "/finances/supplier-invoices?invoice=si1&book=b1");
    expect(screen.getByRole("link", { name: "Aus Lieferantenrechnungen hinzufügen" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Zahlung von Hand" })).toBeInTheDocument();
  });

  it("heruntergeladen: gesperrt mit Datum und Uhrzeit, nur «Erneut herunterladen»", async () => {
    await openEditor({ ...order, status: "exported", exported_at: "2027-03-30T14:05:00Z" });
    expect(screen.getByText(/Heruntergeladen am 30\.03\.2027 um 16:05\. Die Zahlungen sind gesperrt/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Erneut herunterladen" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Zahlung von Hand" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Aus Lieferantenrechnungen hinzufügen" })).not.toBeInTheDocument();
  });
});
