import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { FinanceAsset, FinanceAssetPlan, LedgerAccountNode } from "@/types/api";

import { AssetsView } from "./assets-view";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
  ApiError: class ApiError extends Error { detail: unknown; constructor(d: unknown) { super("api"); this.detail = d; } },
}));
const confirmMock = vi.fn();
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));
const toastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/finances/assets",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

const assetAccount: LedgerAccountNode = {
  id: "la-1500", parent_id: null, kind: "asset", number: "1500", name: "Mobiliar", template_key: null,
  is_group: false, is_archived: false, is_money_account: false, finance_account_name: null,
};
const expenseAccount: LedgerAccountNode = {
  id: "la-6900", parent_id: null, kind: "expense", number: "6900", name: "Abschreibungen", template_key: null,
  is_group: false, is_archived: false, is_money_account: false, finance_account_name: null,
};
const asset: FinanceAsset = {
  id: "as-1", name: "Festzelt", description: null, acquisition_value_rappen: 120000, acquisition_date: "2024-06-01",
  useful_life_years: 3, method: "linear", first_year_mode: "full", currency: "CHF",
  asset_account: { id: "la-1500", number: "1500", name: "Mobiliar" },
  depreciation_account: { id: "la-6900", number: "6900", name: "Abschreibungen" },
  is_archived: false, booked_total_rappen: 40000, residual_rappen: 80000, fully_depreciated: false,
  next_bookable_year: 2025, created_at: "2024-06-01T00:00:00Z", lock_version: 2,
};
const plan: FinanceAssetPlan = {
  asset,
  periods: [
    { year: 2024, depreciation_rappen: 40000, opening_rappen: 120000, closing_rappen: 80000, booked: true, booked_rappen: 40000, booked_entry_id: "e-1", booked_entry_number: 7, year_closed: false, can_book: false },
    { year: 2025, depreciation_rappen: 40000, opening_rappen: 80000, closing_rappen: 40000, booked: false, booked_rappen: 0, booked_entry_id: null, booked_entry_number: null, year_closed: false, can_book: true },
    { year: 2026, depreciation_rappen: 40000, opening_rappen: 40000, closing_rappen: 0, booked: false, booked_rappen: 0, booked_entry_id: null, booked_entry_number: null, year_closed: false, can_book: true },
  ],
};

beforeEach(() => {
  fetchMock.mockReset();
  confirmMock.mockReset();
  toastMock.mockReset();
  fetchMock.mockImplementation((url: string) => {
    if (url === "/api/finance/assets/as-1") return Promise.resolve(plan);
    if (url === "/api/finance/assets/as-1/book") return Promise.resolve(plan);
    return Promise.resolve([asset]);
  });
});

describe("Kasse › Abschreibungen", () => {
  it("zeigt die Anlagenliste und öffnet den Abschreibungsplan", async () => {
    render(<AssetsView books={[]} initialAccounts={[assetAccount, expenseAccount]} initialAssets={[asset]} currency="CHF" canWrite />);
    expect(screen.getByRole("button", { name: "Neue Anlage" })).toBeInTheDocument();
    const nameButton = screen.getByRole("button", { name: "Festzelt" });
    await act(async () => { fireEvent.click(nameButton); });
    const dialog = await screen.findByRole("dialog");
    // Plan geladen, gebuchtes Jahr 2024 und buchbares Jahr 2025 (Aktion «Buchen») sichtbar
    expect(within(dialog).getByText("2024")).toBeInTheDocument();
    expect(within(dialog).getAllByRole("button", { name: "Buchen" }).length).toBeGreaterThan(0);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/finance/assets/as-1"));
  });

  it("bucht ein fälliges Jahr nach Rückfrage", async () => {
    confirmMock.mockResolvedValue(true);
    render(<AssetsView books={[]} initialAccounts={[assetAccount, expenseAccount]} initialAssets={[asset]} currency="CHF" canWrite />);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Festzelt" })); });
    const dialog = await screen.findByRole("dialog");
    await act(async () => { fireEvent.click(within(dialog).getAllByRole("button", { name: "Buchen" })[0]); });
    expect(confirmMock).toHaveBeenCalled();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/finance/assets/as-1/book", expect.objectContaining({ method: "POST" })));
  });

  it("verbirgt Schreibaktionen ohne das Recht", () => {
    render(<AssetsView books={[]} initialAccounts={[assetAccount, expenseAccount]} initialAssets={[asset]} currency="CHF" canWrite={false} />);
    expect(screen.queryByRole("button", { name: "Neue Anlage" })).not.toBeInTheDocument();
  });
});
