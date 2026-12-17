import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { FinesView } from "./fines-view";
import type { TodoFineListItem } from "@/types/api";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => fetchMock(...args) }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
const toastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }), usePathname: () => "/finances", useSearchParams: () => new URLSearchParams() }));

// Busse aus einem abgeschlossenen Jahr: nicht mehr wieder zu öffnen, nur zurückzuerstatten
const collected: TodoFineListItem = {
  id: "tf-1", status: "collected", todo_id: "t-1", task: "Protokoll schreiben", participant_id: "p-1", participant_name: "Anna",
  tariff_name: null, rule_name: "Standard", matching_rules: [], due_date: "2026-11-01", completed_on: "2026-11-05", days_late: 4,
  amount: 12.5, account_id: "a-1", currency_label: "CHF", collected_at: "2026-11-06T10:00:00Z", collected_by_display_name: "Kasse",
  delete_comment: null, deleted_at: null, deleted_by_display_name: null, can_reopen: false, can_refund: true,
};

beforeEach(() => {
  fetchMock.mockReset();
  toastMock.mockReset();
});

describe("FinesView: Busse zurückerstatten", () => {
  it("nur mit Finanz-Recht sichtbar", () => {
    render(<FinesView initialFines={[]} initialTodoFines={[collected]} accounts={[]} canWrite ownOnly={false} />);
    fireEvent.click(screen.getByRole("tab", { name: /Kassiert/ }));
    expect(screen.queryByRole("button", { name: "Zurückerstatten" })).not.toBeInTheDocument();
  });

  it("verlangt eine Begründung und bucht zurück", async () => {
    fetchMock.mockResolvedValue({ ...collected, status: "refunded", refund_reason: "Doppelt bezahlt", can_refund: false });
    render(<FinesView initialFines={[]} initialTodoFines={[collected]} accounts={[]} canWrite canRefund ownOnly={false} />);
    fireEvent.click(screen.getByRole("tab", { name: /Kassiert/ }));
    fireEvent.click(screen.getByRole("button", { name: "Zurückerstatten" }));
    const dialog = await screen.findByRole("dialog");
    const confirmButton = within(dialog).getByRole("button", { name: "Zurückerstatten" });
    expect(confirmButton).toBeDisabled();
    fireEvent.change(within(dialog).getByRole("textbox", { name: /^Begründung/ }), { target: { value: "Doppelt bezahlt" } });
    await act(async () => { fireEvent.click(confirmButton); });
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith("/api/todo-fines/tf-1/refund", { method: "POST", body: JSON.stringify({ reason: "Doppelt bezahlt" }) })
    );
    expect(toastMock).toHaveBeenCalledWith("Busse von Anna zurückerstattet", "success");
  });
});
