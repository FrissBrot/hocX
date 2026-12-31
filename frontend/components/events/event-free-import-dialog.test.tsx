import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { EventFreeImportAnalysis } from "@/types/api";

const apiFetch = vi.fn();
const showToast = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiBaseUrl: "", LONG_RUNNING_TIMEOUT_MS: 1, browserApiFetch: (...args: unknown[]) => apiFetch(...args) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { EventFreeImportDialog, isImageOrPdf } from "./event-free-import-dialog";

function row(row_number: number, date: string, overrides: Partial<EventFreeImportAnalysis["preview"]["rows"][number]> = {}) {
  return { row_number, event_date: date, event_end_date: null, tag: null, title: "Probe", description: null, participant_count: 0, error: null, status: "ready" as const, notes: [], ...overrides };
}

const analysis: EventFreeImportAnalysis = {
  headers: ["event_date", "title"],
  rows: [["2027-01-05", "Probe"], ["2027-01-12", "Probe"], ["", "Höck"]],
  column_map: { event_date: "event_date", title: "title" },
  preview: {
    detected_columns: ["event_date", "title"],
    resolved_map: { event_date: "event_date", title: "title" },
    rows: [
      row(2, "2027-01-05", { series_id: "s1", source_row: 1 }),
      row(3, "2027-01-12", { series_id: "s1", source_row: 1 }),
      row(4, "", { title: "Höck", error: "x", error_code: "startDateMissing", error_params: { row: 4 }, source_row: 2, notes: [{ code: "yearOpen", params: {} }] }),
    ],
    valid_count: 2,
    error_count: 1,
  },
  year: 2027,
  year_source: "weekday",
  assumptions: [],
  questions: [{ kind: "year", options: [2026, 2027], rows: 1 }],
  series: [{ id: "s1", label: "jeden Dienstag Probe", source_row: 1, weekday: 1, interval_weeks: 1, nth: null, start: "2027-01-05", end: "2027-01-12", count: 2, problem: null, has_exception: false }],
  columns: [],
  ignored_rows: 0,
};

beforeEach(() => {
  apiFetch.mockReset();
  showToast.mockReset();
  apiFetch.mockImplementation(async (url: string, init?: { body?: string }) => {
    if (url === "/api/events/import-free/analyze-text") return analysis;
    if (url === "/api/events/import-rows") return { batch_id: "b-9", created_count: 1, skipped_count: 2, skipped_duplicate_rows: [], events: [], _body: init?.body };
    throw new Error(url);
  });
});

describe("EventFreeImportDialog (1.19 I2)", { timeout: 30_000 }, () => {
  it("deutet Text, zeigt Wiederholung und Jahr-Rückfrage und übernimmt nur die gewählten Zeilen", async () => {
    const onImported = vi.fn();
    render(
      <ConfirmProvider>
        <EventFreeImportDialog open onClose={vi.fn()} onImported={onImported} onUndo={vi.fn()} />
      </ConfirmProvider>,
    );
    fireEvent.change(screen.getByLabelText(/^Deine Liste/), { target: { value: "jeden Dienstag Probe bis 12.1." } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Vorschlag erstellen" }));
    });
    expect(JSON.parse(apiFetch.mock.calls[0][1].body)).toEqual({ text: "jeden Dienstag Probe bis 12.1.", answers: { year: null, series: {} } });
    expect(await screen.findByText("Jahr: 2027 passt zu den Wochentagen", {}, { timeout: 10_000 })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "2026" })).toBeInTheDocument();
    const group = screen.getByRole("checkbox", { name: "Alle Termine der Wiederholung «jeden Dienstag Probe» übernehmen" });
    expect(group).toBeChecked();
    // Termine der Wiederholung erst auf Wunsch (Design 1.19 Nr. 122)
    expect(screen.queryByRole("checkbox", { name: "Zeile 1 übernehmen: Probe" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "2 Termine zeigen" }));
    // Ein Termin der Serie einzeln abwählen
    fireEvent.click(screen.getAllByRole("checkbox", { name: "Zeile 1 übernehmen: Probe" })[0]);
    expect(group).not.toBeChecked();
    expect(screen.getByText(/1 von 3 gewählt/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "1 Termin übernehmen" }));
    const confirmButton = await screen.findByRole("button", { name: "Anlegen" });
    await act(async () => {
      fireEvent.click(confirmButton);
    });
    await waitFor(() => expect(onImported).toHaveBeenCalled());
    const body = JSON.parse(onImported.mock.calls[0][0]._body as string);
    expect(body.source).toBe("text");
    expect(body.options.selected_rows).toEqual([3]);
    expect(body.rows).toEqual(analysis.rows);
  });
});

describe("EventFreeImportDialog: leere Liste (Design 1.19 Nr. 122)", { timeout: 30_000 }, () => {
  it("zeigt «Keine Termine erkannt» und führt mit «Text anpassen» zurück", async () => {
    apiFetch.mockImplementation(async () => ({ ...analysis, rows: [], preview: { ...analysis.preview, rows: [], valid_count: 0, error_count: 0 }, series: [], questions: [] }));
    render(
      <ConfirmProvider>
        <EventFreeImportDialog open onClose={vi.fn()} onImported={vi.fn()} />
      </ConfirmProvider>,
    );
    fireEvent.change(screen.getByLabelText(/^Deine Liste/), { target: { value: "nur Text" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Vorschlag erstellen" }));
    });
    expect(await screen.findByText("Keine Termine erkannt")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Text anpassen" }));
    expect(screen.getByLabelText(/^Deine Liste/)).toHaveValue("nur Text");
  });
});

describe("isImageOrPdf (1.19 I3)", () => {
  it("wählt die Bild-Route nur für Fotos und PDFs", () => {
    expect(isImageOrPdf(new File(["x"], "programm.jpg", { type: "image/jpeg" }))).toBe(true);
    expect(isImageOrPdf(new File(["x"], "aushang.HEIC", { type: "" }))).toBe(true);
    expect(isImageOrPdf(new File(["x"], "liste.pdf", { type: "application/pdf" }))).toBe(true);
    expect(isImageOrPdf(new File(["x"], "liste.xlsx", { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }))).toBe(false);
    expect(isImageOrPdf(new File(["x"], "liste.csv", { type: "text/csv" }))).toBe(false);
  });
});
