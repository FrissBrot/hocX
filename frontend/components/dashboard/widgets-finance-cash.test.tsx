import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const fetchMock = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: fetchMock }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/lib/inbox/inbox-store", () => ({ markInboxSubjectSeen: vi.fn(), notifyInboxChanged: vi.fn() }));

import { CashWidgetBody } from "./widgets-finance";

const account = (id: string, name: string) => ({ id, name, description: null, balance: "10.00", currency_label: "CHF" });
const widget = (accounts: ReturnType<typeof account>[]) =>
  ({ state: "normal", actions: ["create_transaction"], data: { accounts } }) as never;

beforeEach(() => fetchMock.mockReset().mockResolvedValue({}));

async function bookExpense() {
  const [amount, description] = screen.getAllByRole("textbox");
  fireEvent.change(amount, { target: { value: "5" } });
  fireEvent.change(description, { target: { value: "Kaffee" } });
  fireEvent.submit(amount.closest("form")!);
  await waitFor(() => expect(fetchMock).toHaveBeenCalled());
}

// Die Kachel buchte auf ein Konto, das nicht (mehr) im Auswahlfeld steht: der Zustand hielt die
// erste Konto-ID vom ersten Rendern, auch wenn die Konten erst später kamen oder wechselten.
it("bucht auf das gezeigte Konto, wenn die Konten erst nach dem ersten Rendern kommen", async () => {
  const { rerender } = render(<CashWidgetBody widget={widget([])} onChanged={vi.fn()} />);
  rerender(<CashWidgetBody widget={widget([account("a1", "Kasse")])} onChanged={vi.fn()} />);
  await bookExpense();
  expect(fetchMock.mock.calls[0][0]).toBe("/api/finance/accounts/a1/transactions");
});

it("bucht auf das gezeigte Konto, wenn das gewählte Konto verschwindet", async () => {
  const { rerender } = render(<CashWidgetBody widget={widget([account("a1", "Kasse"), account("a2", "Post")])} onChanged={vi.fn()} />);
  rerender(<CashWidgetBody widget={widget([account("a2", "Post")])} onChanged={vi.fn()} />);
  await bookExpense();
  expect(fetchMock.mock.calls[0][0]).toBe("/api/finance/accounts/a2/transactions");
});
