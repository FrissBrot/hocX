// Import-Dialoge der Mitgliederliste: Vorschau «Bestehende aktualisieren» zeigt Feldnamen übersetzt (nicht
// die internen Schlüssel wie «phone_mobile»); die Fehlerzeilen-CSV neutralisiert Formelzeichen
// (Zellen aus der Importdatei dürfen in Excel keine Formel starten).
import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: (url: string, init?: unknown) => api(url, init),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

import { ParticipantImportDialog } from "./participant-import-dialog";
import { ParticipantUpdateImportDialog } from "./participant-update-import-dialog";

async function chooseFile() {
  const input = document.querySelector<HTMLInputElement>('[data-testid="tabular-import-file"]')!;
  const file = new File(["x"], "liste.csv", { type: "text/csv" });
  await act(async () => {
    fireEvent.change(input, { target: { files: [file] } });
  });
}

beforeEach(() => vi.clearAllMocks());

describe("Import «Bestehende aktualisieren»", () => {
  it("zeigt die geänderten Felder mit Beschriftung statt internem Schlüssel", async () => {
    api.mockResolvedValue({
      detected_columns: ["Name", "Mobil"], resolved_map: { display_name: "Name" },
      new_count: 0, updated_count: 1, unchanged_count: 0, unclear_count: 0, error_count: 0, managed_fields_skipped: [],
      rows: [{
        row_number: 2, status: "updated", display_name: "Anna Muster", email: null, error_code: null, skipped_managed: [],
        changes: [{ field: "phone_mobile", old: null, new: "+41791234567" }, { field: "joined_at", old: null, new: "2020-01-01" }],
      }],
    });
    render(<ParticipantUpdateImportDialog open onClose={() => {}} canContact onApplied={() => {}} />);
    await chooseFile();
    const list = await screen.findByText(/\+41791234567/);
    const text = list.closest("ul")!.textContent ?? "";
    expect(text).not.toMatch(/phone_mobile|joined_at/);
  });
});

describe("Import Fehlerzeilen-CSV", () => {
  it("neutralisiert Zellen, die mit einem Formelzeichen beginnen", async () => {
    api.mockResolvedValue({
      detected_columns: ["Name"], resolved_map: {},
      new_count: 0, duplicate_count: 0, skipped_count: 0, error_count: 1,
      rows: [{ row_number: 2, status: "error", display_name: "=HYPERLINK(\"http://x\")", first_name: null, last_name: null, email: "+evil@example.org", joined_at: null, error_code: "nameMissing" }],
    });
    let blob: Blob | null = null;
    URL.createObjectURL = vi.fn((b: Blob) => { blob = b; return "blob:x"; });
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    render(<ParticipantImportDialog open onClose={() => {}} onImported={() => {}} />);
    await chooseFile();
    await screen.findByText("Fehlerzeilen herunterladen");
    fireEvent.click(screen.getByRole("button", { name: "Fehlerzeilen herunterladen" }));
    const csv = await new Promise<string>((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.readAsText(blob!);
    });
    expect(csv).not.toMatch(/"=HYPERLINK/);
    expect(csv).not.toMatch(/;"\+evil/);
  });
});
