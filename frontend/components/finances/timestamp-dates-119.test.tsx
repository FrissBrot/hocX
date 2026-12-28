import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ArchiveView } from "./archive-view";
import { CreditBalancesPanel } from "./credit-balances-panel";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }), useSearchParams: () => new URLSearchParams() }));

// 23:30 UTC am 27.12. ist in der Schweiz bereits der 28.12. (Winterzeit, UTC+1)
const NIGHT = "2026-12-27T23:30:00Z";

describe("Zeitstempel als Schweizer Kalendertag (1.19)", () => {
  it("Guthaben: Datum des Guthabens", async () => {
    fetchMock.mockResolvedValue({
      open_rappen: 500,
      credits: [{ id: "c1", payer_name: "Muster", source_invoice_number: "R-1", amount_rappen: 500, created_at: NIGHT, status: "open", suggested_invoices: [], refund_possible: false }],
    });
    render(<CreditBalancesPanel bk={(path) => path} money={(rp) => String((rp ?? 0) / 100)} canWrite={false} />);
    await waitFor(() => expect(screen.getByText("Muster")).toBeInTheDocument());
    expect(screen.getByText("28.12.2026")).toBeInTheDocument();
  });

  it("Archiv: Importdatum", () => {
    const batch = {
      id: "b1", book_id: "k", book_name: "Kasse", year_label: "2019", year_start: "2019-01-01", year_end: "2019-12-31", source_filename: "a.csv",
      source_format: "csv" as const, imported_at: NIGHT, imported_by_name: null, rows: 1, warning_count: 0, income_rappen: 0, expense_rappen: 0, currency: "CHF",
    };
    render(<ArchiveView books={[]} initialBatches={[batch]} canManage={false} currency="CHF" />);
    expect(screen.getByText("28.12.2026")).toBeInTheDocument();
  });
});
