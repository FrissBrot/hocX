import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn() }));
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: apiFetch };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

import type { ListImportPreview } from "@/lib/lists/list-import";
import type { StructuredListDefinition } from "@/types/api";

import { ListImportDialog } from "./list-import-dialog";

const definition = {
  id: "list-1", tenant_id: "t1", name: "Ämtli", description: null, label_column_id: "k1", responsible_column_id: "k2",
  is_active: true, content_version: 1, created_at: "", updated_at: "",
  columns: [
    { id: "k1", title: "Aufgabe", value_type: "text", sort_index: 10 },
    { id: "k2", title: "Verantwortlich", value_type: "participant", sort_index: 20 },
  ],
} as StructuredListDefinition;

const preview: ListImportPreview = {
  detected_columns: ["Aufgabe", "Verantwortlich"],
  resolved_map: { k1: "Aufgabe", k2: "Verantwortlich" },
  rows: [{
    index: 0, row_number: 2, action: "create", open_count: 1,
    cells: [
      { column_id: "k1", text: "Zelte", tokens: [] },
      { column_id: "k2", text: "Max Muster", tokens: [{
        text: "Max Muster", status: "ambiguous", id: null, label: null,
        candidates: [{ id: "p-a", label: "Max Muster (Max Muster)", inactive: false }, { id: "p-b", label: "Max Muster", inactive: true }],
      }] },
    ],
  }],
  create_count: 1, update_count: 0, open_count: 1, skipped_empty: 0, people_allowed: true, can_create_people: false,
};

function renderDialog() {
  return render(
    <ListImportDialog open onClose={vi.fn()} definition={definition} availableParticipants={[]} availableEvents={[]} onImported={vi.fn()} />
  );
}

async function chooseFile() {
  const input = document.querySelector<HTMLInputElement>('[data-testid="tabular-import-file"]')!;
  await act(async () => {
    fireEvent.change(input, { target: { files: [new File(["x"], "liste.csv", { type: "text/csv" })] } });
  });
}

describe("ListImportDialog", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
  });

  it("zeigt Mehrdeutiges zur Auswahl und sendet die Wahl beim Import mit", async () => {
    apiFetch.mockImplementation(async (path: string) => (path.endsWith("/import/preview") ? preview : { created: 1, updated: 0, people_created: 0, open_count: 0 }));
    renderDialog();
    await chooseFile();
    expect(await screen.findByText("Mehrdeutig – bitte wählen")).toBeInTheDocument();
    expect(screen.getByText("1 Wert ohne Zuordnung bleibt leer")).toBeInTheDocument();

    const trigger = screen.getByRole("button", { name: "Zuordnung für «Max Muster» wählen" });
    await act(async () => {
      fireEvent.click(trigger);
    });
    await act(async () => {
      fireEvent.click(await screen.findByRole("option", { name: "Max Muster (inaktiv)" }));
    });
    await waitFor(() => expect(screen.queryByText("1 Wert ohne Zuordnung bleibt leer")).not.toBeInTheDocument());

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "1 Zeile importieren" }));
    });
    const [path, init] = apiFetch.mock.calls.at(-1)!;
    expect(path).toBe("/api/lists/list-1/import");
    const options = JSON.parse((init.body as FormData).get("options") as string);
    expect(options).toEqual({ choices: { "0:k2:0": "p-b" }, create_missing_people: false, key_column: null });
    expect(toast).toHaveBeenCalledWith(expect.stringContaining("1 neu"), "success");
  });

  it("Beispiel kommt vom Backend und wird erst beim Aufklappen geladen", async () => {
    apiFetch.mockResolvedValue({
      columns: [{ field: "k1", header: "Aufgabe", format: "text", required: false }, { field: "k2", header: "Verantwortlich", format: "participant", required: false }],
      rows: [["Zelte", "Vorname Nachname"]],
    });
    renderDialog();
    expect(apiFetch).not.toHaveBeenCalled();
    const details = screen.getByText("Beispiel anzeigen").closest("details")!;
    await act(async () => {
      details.open = true;
      fireEvent(details, new Event("toggle"));
    });
    expect(apiFetch).toHaveBeenCalledWith("/api/lists/list-1/import-format");
    expect(await screen.findByText("Zelte")).toBeInTheDocument();
    expect(screen.getByText(/^Ein Teilnehmer: Eine Person/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Excel" })).toHaveAttribute("href", "/api/lists/list-1/import-template?format=xlsx");
  });
});
