import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { FinanceTransactionForm } from "./finance-transaction-form";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => fetchMock(...args) }));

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
    await waitFor(() => expect(onAdd).toHaveBeenCalledWith({ transaction_date: "2026-12-01", description: "Material", amount: 1234.5, event_id: null }));
  });

  it("belegt den Termin des Protokolls vor und bucht mit ihm (1.16)", async () => {
    fetchMock.mockResolvedValue([{ id: "ev-1", title: "Sommerlager", event_date: "2026-07-08", event_end_date: null, is_cancelled: false }]);
    const onAdd = vi.fn().mockResolvedValue(true);
    render(<FinanceTransactionForm defaultDate="2026-12-01" currency="CHF" defaultEventId="ev-1" onAdd={onAdd} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Termin" })).toHaveTextContent("Sommerlager"));
    expect(fetchMock).toHaveBeenCalledWith("/api/finance/event-options?event_id=ev-1", expect.anything());
    fireEvent.change(screen.getByPlaceholderText("Beschreibung"), { target: { value: "Brot" } });
    fireEvent.change(screen.getByPlaceholderText("CHF"), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Erfassen" }));
    await waitFor(() => expect(onAdd).toHaveBeenCalledWith(expect.objectContaining({ event_id: "ev-1" })));
  });
});
