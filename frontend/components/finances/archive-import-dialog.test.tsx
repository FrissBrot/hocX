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
  undated_rows: 0, undated_options: [],
};

function next() {
  fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
}

describe("Alte Buchhaltung importieren (1.19 B0)", () => {
  it("führt durch Datei, Zuordnung, Prüfen und Importieren und fragt vor dem Ersetzen", async () => {
    fetchMock.mockReset();
    fetchMock.mockResolvedValueOnce(preview).mockResolvedValueOnce({ batches: [{ id: "b1", year_label: "2019", rows: 2, warning_count: 1, replaced: true }] });
    confirmMock.mockReset();
    confirmMock.mockResolvedValue(true);
    const onImported = vi.fn();
    render(<ArchiveImportDialog open bookId={null} bookName="Vereinskasse" currency="CHF" onClose={vi.fn()} onImported={onImported} />);
    expect(screen.getByText(/verändern keine Salden/)).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Schritte" })).toBeInTheDocument();
    fireEvent.change(screen.getByTestId("tabular-import-file"), { target: { files: [new File(["x"], "Kasse 2019.csv", { type: "text/csv" })] } });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/finance/archive/preview", expect.objectContaining({ method: "POST" })));
    // 1 · Datei: Jahr kommt aus dem Datum (kein festes Geschäftsjahr mehr)
    expect(await screen.findByText(/Geschäftsjahr ihres Datums/)).toBeInTheDocument();
    next();
    // 2 · Zuordnung je Spalte mit Beispiel
    expect(screen.getByRole("columnheader", { name: "Spalte in der Datei" })).toBeInTheDocument();
    expect(screen.getByText("-80.50")).toBeInTheDocument();
    expect(screen.getByText(/Erkannt: Datum als/)).toBeInTheDocument();
    next();
    // 3 · Prüfen: Kennzahlen, Aufteilung je Jahr, Zeilen mit Auffälligkeit und Rohwert
    expect(screen.getByText("Datum ungültig")).toBeInTheDocument();
    expect(screen.getByText("abc").tagName).toBe("EM");
    expect(screen.getByText("alle werden übernommen")).toBeInTheDocument();
    expect(screen.getByText("ersetzt Import")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: "Nur Auffällige" }));
    expect(screen.queryByText("Seile")).not.toBeInTheDocument();
    next();
    // 4 · Importieren: Zusammenfassung
    expect(screen.getAllByText("Import/Archiv (ungeprüft)").length).toBeGreaterThan(0);
    expect(screen.getByText(/2019 · Vereinskasse/)).toBeInTheDocument();
    expect(screen.getAllByText(/wird ersetzt/).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Als Archiv importieren" }));
    await waitFor(() => expect(onImported).toHaveBeenCalled());
    expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ title: "Bisherigen Import ersetzen?" }));
    const body = fetchMock.mock.calls[1][1].body as FormData;
    expect(JSON.parse(String(body.get("payload")))).toEqual({ category_accounts: { Material: "a-mat" }, replace: true });
    expect(body.get("year")).toBeNull();
  });

  it("Datum ohne Jahr: Prüfen sperrt, bis ein Geschäftsjahr gewählt ist, und sendet die Wahl mit", async () => {
    fetchMock.mockReset();
    const undated = {
      ...preview, years: [], undated_rows: 1, warning_count: 1,
      undated_options: [{ label: "2020", start: "2020-01-01", end: "2020-12-31" }, { label: "2019", start: "2019-01-01", end: "2019-12-31" }],
      rows: [{ ...preview.rows[0], entry_date: null, date_raw: "3.1.", warnings: ["year_missing"], year_start: null }],
    };
    const chosen = { ...preview, undated_rows: 1, undated_options: undated.undated_options,
      rows: [{ ...preview.rows[0], entry_date: "2019-01-03", date_raw: "3.1." }] };
    fetchMock.mockResolvedValueOnce(undated).mockResolvedValueOnce(chosen);
    render(<ArchiveImportDialog open bookId={null} currency="CHF" onClose={vi.fn()} onImported={vi.fn()} />);
    fireEvent.change(screen.getByTestId("tabular-import-file"), { target: { files: [new File(["x"], "Kasse.csv", { type: "text/csv" })] } });
    await screen.findByText(/Geschäftsjahr ihres Datums/);
    next();
    next();
    expect(screen.getByText("Jahr wählen")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Weiter" })).toBeDisabled();
    fireEvent.keyDown(screen.getByRole("button", { name: "Geschäftsjahr für Daten ohne Jahr" }), { key: "ArrowDown" });
    fireEvent.click(await screen.findByRole("option", { name: "2019" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect((fetchMock.mock.calls[1][1].body as FormData).get("undated_year")).toBe("2019-01-01");
    await waitFor(() => expect(screen.getByRole("button", { name: "Weiter" })).toBeEnabled());
  });
});
