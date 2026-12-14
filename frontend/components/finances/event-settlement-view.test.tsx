import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { EventSettlementView } from "./event-settlement-view";
import type { EventSettlement } from "@/types/api";

vi.mock("@/components/documents/export-dialog", () => ({
  DocumentExportButton: ({ label, context }: { label: string; context: { documentType: string; params: Record<string, string> } }) => (
    <button type="button" data-doc={context.documentType} data-event={context.params.event_id}>{label}</button>
  ),
}));

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  LONG_RUNNING_TIMEOUT_MS: 1000,
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

const settlement: EventSettlement = {
  event: { id: "ev-1", title: "Sommerlager", event_date: "2026-07-08", event_end_date: "2026-07-18", is_cancelled: false },
  accounts: [
    {
      account_id: "acc-1", account_name: "Lagerkasse", currency_label: "CHF", income: 500, expenses: -120.5, net: 379.5,
      transactions: [
        { id: "tx-1", account_id: "acc-1", amount: 500, description: "Beiträge", transaction_date: "2026-07-08", protocol_id: null, created_at: "2026-07-08", running_balance: null },
        { id: "tx-2", account_id: "acc-1", amount: -120.5, description: "Einkauf", transaction_date: "2026-07-09", protocol_id: null, created_at: "2026-07-09", running_balance: null, receipt_count: 1 },
      ],
    },
  ],
  totals: [{ currency_label: "CHF", income: 500, expenses: -120.5, net: 379.5 }],
  transaction_count: 2,
};

describe("Abrechnung je Termin", () => {
  it("zeigt Summen, Buchungen und exportiert über das Document Studio mit dem Termin", () => {
    render(<EventSettlementView settlement={settlement} categories={[]} />);
    expect(screen.getByRole("heading", { level: 1, name: /Abrechnung: Sommerlager/ })).toBeInTheDocument();
    expect(screen.getByText("Beiträge")).toBeInTheDocument();
    expect(screen.getByText("Einkauf")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Lagerkasse" })).toBeInTheDocument();
    const exportButton = screen.getByRole("button", { name: "Exportieren" });
    expect(exportButton).toHaveAttribute("data-doc", "transactions");
    expect(exportButton).toHaveAttribute("data-event", "ev-1");
  });

  it("meldet einen Termin ohne Buchungen", () => {
    render(<EventSettlementView settlement={{ ...settlement, accounts: [], totals: [], transaction_count: 0 }} categories={[]} />);
    expect(screen.getByText("Noch keine Buchungen")).toBeInTheDocument();
  });

  it("zeigt die Belege je Buchung im Dialog und bietet den ZIP-Export an (1.16)", async () => {
    fetchMock.mockResolvedValue([
      {
        id: "r-1", transaction_id: "tx-2", file_name: "quittung.pdf", mime_type: "application/pdf", size_bytes: 2048, scan_status: "clean",
        is_image: false, classification: 1, created_at: "2026-07-09T10:00:00Z", created_by_name: "Kassierin", deletable: true,
      },
    ]);
    render(<EventSettlementView settlement={settlement} categories={[]} />);
    expect(screen.getByRole("columnheader", { name: "Belege" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Belege als ZIP" })).toBeEnabled();
    // Nur lesend: Buchung ohne Beleg hat keinen Knopf, die mit Beleg zeigt die Anzahl
    expect(screen.queryByRole("button", { name: /Belege zu «Beiträge»/ })).not.toBeInTheDocument();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "1 Beleg zu «Einkauf»" })); });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/finance/transactions/tx-2/receipts"));
    expect(await screen.findByRole("link", { name: "quittung.pdf" })).toHaveAttribute("href", "/api/finance/receipts/r-1/content");
    expect(screen.queryByRole("button", { name: "quittung.pdf löschen" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Beleg hinzufügen/ })).not.toBeInTheDocument();
  });

  it("ZIP-Export ohne Belege ist gesperrt", () => {
    const empty = { ...settlement, accounts: settlement.accounts.map((account) => ({ ...account, transactions: account.transactions.map((tx) => ({ ...tx, receipt_count: 0 })) })) };
    render(<EventSettlementView settlement={empty} categories={[]} />);
    expect(screen.getByRole("button", { name: "Belege als ZIP" })).toBeDisabled();
  });
});
