import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { EventSettlementView } from "./event-settlement-view";
import type { EventSettlement } from "@/types/api";

vi.mock("@/components/documents/export-dialog", () => ({
  DocumentExportButton: ({ label, context }: { label: string; context: { documentType: string; params: Record<string, string> } }) => (
    <button type="button" data-doc={context.documentType} data-event={context.params.event_id}>{label}</button>
  ),
}));

const settlement: EventSettlement = {
  event: { id: "ev-1", title: "Sommerlager", event_date: "2026-07-08", event_end_date: "2026-07-18", is_cancelled: false },
  accounts: [
    {
      account_id: "acc-1", account_name: "Lagerkasse", currency_label: "CHF", income: 500, expenses: -120.5, net: 379.5,
      transactions: [
        { id: "tx-1", account_id: "acc-1", amount: 500, description: "Beiträge", transaction_date: "2026-07-08", protocol_id: null, created_at: "2026-07-08", running_balance: null },
        { id: "tx-2", account_id: "acc-1", amount: -120.5, description: "Einkauf", transaction_date: "2026-07-09", protocol_id: null, created_at: "2026-07-09", running_balance: null },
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
});
