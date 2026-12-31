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

  it("meldet ohne offene Rechnungen als Auskunft, dass keine Eröffnungsbuchungen entstehen (Design 1.19 Nr. 91)", async () => {
    fetchMock.mockResolvedValue({
      book_id: "b1", chart: "verein", accounts_added: 12, receivables: 0, receivables_rappen: 0, payables: 0, payables_rappen: 0,
      skipped: [], entries: [],
    });
    render(<MethodSwitchPreview bookId="b1" chart="verein" currency="CHF" />);
    expect(await screen.findByText("Keine offenen Rechnungen")).toBeInTheDocument();
    expect(screen.getByText("Es entstehen keine Eröffnungsbuchungen.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("warnt bei widersprüchlichen Rechnungen mit der Nummer im Titel", async () => {
    fetchMock.mockResolvedValue({
      book_id: "b1", chart: "verein", accounts_added: 0, receivables: 0, receivables_rappen: 0, payables: 0, payables_rappen: 0,
      skipped: ["R-0012"], entries: [],
    });
    render(<MethodSwitchPreview bookId="b1" chart="verein" currency="CHF" />);
    expect(await screen.findByText("Nicht eröffnet: R-0012")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Prüfe die Rechnung");
  });
});
