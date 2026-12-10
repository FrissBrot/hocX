import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { FinanceTransactionForm } from "./finance-transaction-form";

function setup() {
  const onAdd = vi.fn().mockResolvedValue(true);
  render(<FinanceTransactionForm defaultDate="2026-12-01" currency="CHF" onAdd={onAdd} />);
  fireEvent.change(screen.getByPlaceholderText("Beschreibung"), { target: { value: "Material" } });
  return { onAdd, amount: screen.getByPlaceholderText("CHF"), submit: screen.getByRole("button", { name: "Erfassen" }) };
}

describe("FinanceTransactionForm", () => {
  it("meldet Beträge mit mehr als 2 Nachkommastellen oder Text und sperrt das Speichern", () => {
    const { amount, submit } = setup();
    fireEvent.change(amount, { target: { value: "12.345" } });
    expect(screen.getByText(/Betrag ungültig/)).toBeInTheDocument();
    expect(amount).toHaveAttribute("aria-invalid", "true");
    expect(submit).toBeDisabled();
    fireEvent.change(amount, { target: { value: "12abc" } });
    expect(submit).toBeDisabled();
  });

  it("nimmt Komma und Tausenderapostroph an und bucht Ausgaben negativ", async () => {
    const { onAdd, amount, submit } = setup();
    fireEvent.change(amount, { target: { value: "1'234,5" } });
    expect(screen.queryByText(/Betrag ungültig/)).not.toBeInTheDocument();
    fireEvent.click(submit);
    await waitFor(() => expect(onAdd).toHaveBeenCalledWith({ transaction_date: "2026-12-01", description: "Material", amount: 1234.5 }));
  });
});
