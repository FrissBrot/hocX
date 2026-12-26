import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { BankCsvImport } from "./bank-csv-import";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  ApiError: class extends Error {},
  LONG_RUNNING_TIMEOUT_MS: 1000,
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

const preview = {
  detected_columns: ["Datum", "Betrag", "Saldo"], resolved_map: { booking_date: "Datum", amount: "Betrag", balance: "Saldo" },
  samples: { Datum: "02.11.2026", Betrag: "49.95", Saldo: "1049.95" }, remembered: true, date_format: "dd.mm.yyyy", decimal: ".",
  rows: [
    { row_number: 2, booking_date: "2026-11-02", value_date: null, amount_rappen: 4995, balance_rappen: 104995, text: "Beitrag", reference: "", counterparty: "", errors: [] },
    { row_number: 3, booking_date: null, value_date: null, amount_rappen: 100, balance_rappen: null, text: "x", reference: "", counterparty: "", errors: ["date_invalid"] },
  ],
  valid_count: 1, error_count: 1, known_count: 0, similar_count: 0, credits_rappen: 4995, debits_rappen: 0, balance_check: "ok", opening_rappen: 100000, closing_rappen: 104995,
};

describe("CSV-Kontoauszug (1.19 C4)", () => {
  it("zeigt Vorschau, Saldo-Kontrolle, gemerkte Zuordnung und Zeilenfehler", async () => {
    fetchMock.mockResolvedValue(preview);
    render(<BankCsvImport open accountId="acc-1" currency="CHF" onClose={vi.fn()} onImported={vi.fn()} />);
    const input = screen.getByTestId("tabular-import-file");
    fireEvent.change(input, { target: { files: [new File(["x"], "auszug.csv", { type: "text/csv" })] } });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/finance/bank/csv-preview", expect.objectContaining({ method: "POST" })));
    expect(await screen.findByText(/Gemerkte Zuordnung verwendet/)).toBeInTheDocument();
    expect(screen.getByText(/Anfangssaldo/)).toBeInTheDocument();
    expect(screen.getByText("Datum ungültig")).toBeInTheDocument();
    // Fehlerhafte Zeile: Einlesen erst nach bewusster Bestätigung der Hinweise
    const importButton = screen.getByRole("button", { name: "1 Zeile einlesen" });
    expect(importButton).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: /trotzdem einlesen/ }));
    expect(importButton).not.toBeDisabled();
  });
});
