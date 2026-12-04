import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { FiscalYear, LedgerCategory } from "@/types/api";

import { FiscalYearsView } from "./fiscal-years-view";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => fetchMock(...args) }));
const confirmMock = vi.fn();
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));
const toastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
vi.mock("next/navigation", () => ({ usePathname: () => "/finances/years", useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }) }));

const closedYear: FiscalYear = {
  id: "fy-2025", label: "2025", start_date: "2025-01-01", end_date: "2025-12-31", status: "closed",
  closed_at: "2026-01-10T10:00:00Z", reopened_at: null, reopen_reason: null, is_current: false, can_close: false,
};
const lastYear: FiscalYear = { ...closedYear, status: "open", closed_at: null, can_close: true };
const current: FiscalYear = { ...lastYear, id: "fy-2026", label: "2026", start_date: "2026-01-01", end_date: "2026-12-31", is_current: true, can_close: false };
const categories: LedgerCategory[] = [
  { id: "c-1", kind: "income", number: "440", name: null, template_key: "fines", is_system: true, is_archived: false, usage_count: 2 },
  { id: "c-2", kind: "expense", number: null, name: "Zeltmaterial", template_key: null, is_system: false, is_archived: false, usage_count: 0 },
];
const balances = { fiscal_year_id: "fy-2026", start_date: null, end_date: null, rows: [], total_debit_rappen: 0, total_credit_rappen: 0, income_rappen: 12345, expense_rappen: 0, result_rappen: 12345 };

beforeEach(() => {
  fetchMock.mockReset();
  confirmMock.mockReset();
  toastMock.mockReset();
  fetchMock.mockImplementation((url: string) => {
    if (url.startsWith("/api/finance/ledger/balances")) return Promise.resolve(balances);
    if (url === "/api/finance/fiscal-years") return Promise.resolve([current, closedYear]);
    return Promise.resolve({});
  });
});

describe("Kasse › Jahre", () => {
  it("schliesst ein vergangenes Jahr erst nach der Rückfrage ab", async () => {
    confirmMock.mockResolvedValue(true);
    render(<FiscalYearsView initialYears={[current, lastYear]} initialCategories={categories} currency="CHF" canWrite canReopen={false} />);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Abschliessen" })); });
    expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/finance/fiscal-years/fy-2025/close", { method: "POST" }));
    expect(screen.getAllByText(/CHF\s*123\.45/).length).toBeGreaterThan(0);
  });

  it("Wiedereröffnen nur mit dem Recht und mit Begründung", async () => {
    const { unmount } = render(<FiscalYearsView initialYears={[current, closedYear]} initialCategories={categories} currency="CHF" canWrite canReopen={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Aktionen für 2025" }));
    expect(screen.queryByRole("menuitem", { name: "Wiedereröffnen" })).not.toBeInTheDocument();
    unmount();

    render(<FiscalYearsView initialYears={[current, closedYear]} initialCategories={categories} currency="CHF" canWrite canReopen />);
    fireEvent.click(screen.getByRole("button", { name: "Aktionen für 2025" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Wiedereröffnen" }));
    const dialog = await screen.findByRole("dialog");
    const field = within(dialog).getByRole("textbox", { name: /^Begründung/ });
    fireEvent.change(field, { target: { value: "Beleg nachgereicht" } });
    await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Wiedereröffnen" })); });
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith("/api/finance/fiscal-years/fy-2025/reopen", { method: "POST", body: JSON.stringify({ reason: "Beleg nachgereicht" }) })
    );
  });

  it("zeigt Vorlagen-Kategorien übersetzt und erlaubt Löschen nur ungenutzter eigener", async () => {
    render(<FiscalYearsView initialYears={[current]} initialCategories={categories} currency="CHF" canWrite canReopen={false} />);
    expect(screen.getByRole("cell", { name: /440\s*Bussen/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Bussen" }));
    expect(screen.queryByRole("menuitem", { name: "Archivieren" })).not.toBeInTheDocument();
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Zeltmaterial" }));
    expect(await screen.findByRole("menuitem", { name: "Löschen" })).toBeInTheDocument();
  });
});
