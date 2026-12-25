import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { EventImportPreview } from "@/types/api";

const apiFetch = vi.fn();
const showToast = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiBaseUrl: "", LONG_RUNNING_TIMEOUT_MS: 1, browserApiFetch: (...args: unknown[]) => apiFetch(...args) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));

import { ConfirmProvider } from "@/contexts/confirm-context";
import { EventImportBatchesModal } from "./event-import-batches-modal";
import { EventImportDialog } from "./event-import-dialog";

const format = { columns: [{ field: "title", header: "Titel", format: "text", required: true }, { field: "event_date", header: "Startdatum", format: "date", required: true }], rows: [] };

function row(row_number: number, overrides: Partial<EventImportPreview["rows"][number]> = {}): EventImportPreview["rows"][number] {
  return { row_number, event_date: "2027-03-14", event_end_date: null, tag: null, title: `T${row_number}`, description: null, participant_count: 0, error: null, status: "ready", ...overrides };
}

const preview: EventImportPreview = {
  detected_columns: ["Titel", "Startdatum"],
  resolved_map: { title: "Titel", event_date: "Startdatum" },
  rows: [
    row(2, { location: "pfarreiheim", location_suggestion: "Pfarreiheim" }),
    row(3, { status: "duplicate", duplicate: { kind: "file", row_number: 2 } }),
    row(4, { tag: "Biber", tag_new: true, tag_key: "biber" }),
    row(5, { status: "error", error: "x", error_code: "titleMissing", error_params: { row: 5 } }),
  ],
  valid_count: 3,
  error_count: 1,
  duplicate_count: 1,
  new_tags: [{ key: "biber", value: "Biber", count: 1 }],
  known_tags: ["Wölfe"],
};

beforeEach(() => {
  apiFetch.mockReset();
  showToast.mockReset();
  apiFetch.mockImplementation(async (url: string, init?: { body?: FormData }) => {
    if (url === "/api/events/import-format") return format;
    if (url === "/api/events/import-csv/preview") return preview;
    if (url === "/api/events/import-csv") {
      return { batch_id: "b-1", created_count: 2, skipped_count: 2, skipped_duplicate_rows: [], events: [], _options: init?.body?.get("options") };
    }
    throw new Error(url);
  });
});

async function openWithFile(onImported = vi.fn(), onUndo = vi.fn()) {
  render(
    <ConfirmProvider>
      <EventImportDialog open onClose={vi.fn()} onImported={onImported} onUndo={onUndo} onShowBatches={vi.fn()} />
    </ConfirmProvider>,
  );
  const input = await waitFor(() => {
    const element = document.querySelector<HTMLInputElement>('[data-testid="tabular-import-file"]');
    if (!element) throw new Error("no input");
    return element;
  });
  // Das Modal öffnet erst nach geladenem Format (ausserhalb von act); sein Rücksetz-Effekt beim Öffnen
  // (ColumnMappingModal, useEffect [open]) muss gelaufen sein, sonst verwirft er die gleich gewählte Datei
  // (CI-Ausreisser 25.12.: Dialog blieb bei «Datei wählen»). Ausstehende Effekte zuerst abarbeiten.
  await act(async () => {});
  await act(async () => {
    fireEvent.change(input, { target: { files: [new File(["x"], "termine.csv", { type: "text/csv" })] } });
  });
  // Grosszügig warten: die CI-Läufe sind parallel und langsam
  await screen.findByText("Wie Zeile 2", {}, { timeout: 10_000 });
}

describe("EventImportDialog (1.19 I1)", { timeout: 30_000 }, () => {
  it("wählt nur bereite Zeilen vor, Fehler nie, und verlangt eine Entscheidung für neue Tags", async () => {
    await openWithFile();
    expect(screen.getByRole("checkbox", { name: "Zeile 2 übernehmen" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Zeile 3 übernehmen" })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Zeile 4 übernehmen" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Zeile 5 übernehmen" })).toBeDisabled();
    expect(screen.getByText("2 von 4 gewählt · 2 werden ausgelassen")).toBeInTheDocument();
    expect(screen.getByText("Vorschlag: Pfarreiheim")).toBeInTheDocument();
    // Neuer Tag ohne Entscheidung: Import gesperrt
    expect(screen.getByRole("button", { name: "2 Termine importieren" })).toBeDisabled();
    // Zeile 4 abwählen: keine Entscheidung mehr nötig, Leertaste schaltet die Zeile
    fireEvent.click(screen.getByRole("checkbox", { name: "Zeile 4 übernehmen" }));
    expect(screen.getByRole("button", { name: "1 Termine importieren" })).toBeEnabled();
  });

  it("fragt vor einem Teilimport nach und sendet Auswahl und Entscheidungen", async () => {
    const onImported = vi.fn();
    const onUndo = vi.fn();
    await openWithFile(onImported, onUndo);
    fireEvent.click(screen.getByRole("checkbox", { name: "Zeile 3 übernehmen" }));
    fireEvent.click(screen.getByRole("button", { name: /‹Biber› gibt es noch nicht/ }));
    fireEvent.click(await screen.findByRole("option", { name: "Zuordnen zu ‹Wölfe›" }));
    fireEvent.click(screen.getByRole("button", { name: "3 Termine importieren" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("3 Termine anlegen · 1 Zeile wird ausgelassen")).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Anlegen" }));
    });
    await waitFor(() => expect(onImported).toHaveBeenCalled());
    const options = JSON.parse(onImported.mock.calls[0][0]._options as string);
    expect(options).toEqual({
      selected_rows: [2, 3, 4],
      allow_duplicate_rows: [3],
      tag_decisions: { biber: { action: "map", tag: "Wölfe" } },
      apply_location_suggestions: true,
    });
    const [, , toastOptions] = showToast.mock.calls[0];
    toastOptions.action.onClick();
    expect(onUndo).toHaveBeenCalledWith("b-1");
  });
});

describe("EventImportBatchesModal", { timeout: 30_000 }, () => {
  it("zeigt vor dem Rückgängig, was gelöscht wird und was bleibt", async () => {
    apiFetch.mockImplementation(async (url: string) => {
      if (url === "/api/events/import-batches") return [];
      if (url.endsWith("/undo-preview")) {
        return { status: "active", created_at: "2026-12-23T13:32:00Z", delete_count: 17, kept_count: 1, kept: [{ id: "e", title: "Waldtag", event_date: "2027-03-14", reason: "linked" }], kept_hidden_count: 0 };
      }
      if (url.endsWith("/undo")) return { deleted_count: 17, deleted_ids: ["x"], kept_count: 1, kept: [], kept_hidden_count: 0 };
      throw new Error(url);
    });
    const onUndone = vi.fn();
    render(<EventImportBatchesModal open undoBatchId="b-1" onClose={vi.fn()} onUndone={onUndone} />);
    expect(await screen.findByText("17 Termine werden gelöscht.")).toBeInTheDocument();
    expect(screen.getByText(/14\.03\.2027 · Waldtag/)).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "17 Termine löschen" }));
    });
    expect(apiFetch).toHaveBeenCalledWith("/api/events/import-batches/b-1/undo", { method: "POST" });
    expect(onUndone).toHaveBeenCalledWith(expect.objectContaining({ deleted_ids: ["x"] }));
  });
});
