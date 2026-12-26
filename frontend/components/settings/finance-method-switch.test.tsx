import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { MethodSwitchPreview } from "./finance-method-switch";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  ApiError: class extends Error {},
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

describe("Methode umstellen – Vorschau (1.19 C3)", () => {
  it("zeigt die Eröffnungsbuchungen mit Soll und Haben", async () => {
    fetchMock.mockResolvedValue({
      book_id: "b1", chart: "verein", accounts_added: 12, receivables: 1, receivables_rappen: 5000, payables: 0, payables_rappen: 0,
      skipped: [],
      entries: [{
        entry_date: "2026-11-02", description: "Eröffnung Rechnung R-1", kind: "receivable", document_number: "R-1",
        lines: [
          { account_number: "110", account_name: "Debitoren", debit_rappen: 5000, credit_rappen: 0, currency: "CHF" },
          { account_number: "600", account_name: "Mitgliederbeiträge", debit_rappen: 0, credit_rappen: 5000, currency: "CHF" },
        ],
      }],
    });
    render(<MethodSwitchPreview bookId="b1" chart="verein" currency="CHF" />);
    expect(await screen.findByText("110 Debitoren")).toBeInTheDocument();
    expect(screen.getByText("600 Mitgliederbeiträge")).toBeInTheDocument();
    expect(screen.getByText("Rechnung R-1")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith("/api/finance/books/b1/method-preview", expect.objectContaining({ method: "POST" }));
  });
});
