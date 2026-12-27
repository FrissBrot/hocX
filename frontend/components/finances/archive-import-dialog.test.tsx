import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ArchiveImportDialog } from "./archive-import-dialog";

const fetchMock = vi.fn();
const confirmMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  ApiError: class extends Error {},
  LONG_RUNNING_TIMEOUT_MS: 1000,
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

const preview = {
  detected_columns: ["Datum", "Text", "Kategorie", "Betrag"],
  resolved_map: { date: "Datum", text: "Text", category: "Kategorie", amount: "Betrag" },
  samples: { Datum: "05.01.2019", Text: "Seile", Kategorie: "Material", Betrag: "-80.50" },
  date_format: "dd.mm.yyyy", decimal: ".", source_format: "csv", row_count: 2, warning_count: 1,
  rows: [
    { row_number: 2, entry_date: "2019-01-05", date_raw: "05.01.2019", text: "Seile", category: "Material", amount_rappen: -8050,
      amount_raw: "-80.50", balance_rappen: null, balance_raw: "", receipt: "", kind: "entry", warnings: [], year_start: "2019-01-01" },
    { row_number: 3, entry_date: null, date_raw: "31.02.2019", text: "Zelt", category: "Material", amount_rappen: null,
      amount_raw: "abc", balance_rappen: null, balance_raw: "", receipt: "", kind: "entry", warnings: ["date_invalid", "amount_invalid"],
      year_start: "2019-01-01" },
  ],
  years: [{ label: "2019", start: "2019-01-01", end: "2019-12-31", rows: 2, warning_count: 1, income_rappen: 0, expense_rappen: 8050,
            existing_imported_at: "2027-01-03T10:00:00Z", existing_rows: 412, has_live_bookings: false }],
  categories: [{ category: "Material", rows: 2, income_rappen: 0, expense_rappen: 8050, suggested_account_id: null }],
  accounts: [{ id: "a-mat", number: "310", name: null, template_key: "material", kind: "expense" }],
};

describe("Alte Buchhaltung importieren (1.19 B0)", () => {
  it("zeigt Auffälligkeiten, Rohwert, Kennzeichnung, Kontovorschlag und fragt vor dem Ersetzen", async () => {
    fetchMock.mockReset();
    fetchMock.mockResolvedValueOnce(preview).mockResolvedValueOnce({ batches: [{ id: "b1", year_label: "2019", rows: 2, warning_count: 1, replaced: true }] });
    confirmMock.mockResolvedValue(true);
    const onImported = vi.fn();
    render(<ArchiveImportDialog open bookId={null} currency="CHF" onClose={vi.fn()} onImported={onImported} />);
    expect(screen.getByText(/verändern keine Salden/)).toBeInTheDocument();
    fireEvent.change(screen.getByTestId("tabular-import-file"), { target: { files: [new File(["x"], "Kasse 2019.csv", { type: "text/csv" })] } });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/finance/archive/preview", expect.objectContaining({ method: "POST" })));
    expect(await screen.findByText("Datum ungültig")).toBeInTheDocument();
    expect(screen.getByText("abc").tagName).toBe("EM");
    expect(screen.getAllByText("Import/Archiv (ungeprüft)").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/wird ersetzt/).length).toBeGreaterThan(0);
    // «Nur Auffällige» blendet die unauffällige Zeile aus
    fireEvent.click(screen.getByRole("checkbox", { name: "Nur Auffällige" }));
    expect(screen.queryByText("Seile")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Als Archiv importieren" }));
    await waitFor(() => expect(onImported).toHaveBeenCalled());
    expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger" }));
    const body = fetchMock.mock.calls[1][1].body as FormData;
    expect(JSON.parse(String(body.get("payload")))).toEqual({ category_accounts: { Material: "a-mat" }, replace: true });
  });
});
