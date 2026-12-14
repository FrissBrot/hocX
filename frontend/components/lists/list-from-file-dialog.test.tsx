import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn() }));
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: apiFetch };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

import { ApiError } from "@/lib/api/client";
import { listNameFromFile, type ListFromFilePreview } from "@/lib/lists/list-import";

import { ListFromFileDialog } from "./list-from-file-dialog";

function suggestion(overrides: Partial<ListFromFilePreview> = {}): ListFromFilePreview {
  return {
    max_columns: 20,
    columns: [
      { key: "c0", source: "Aufgabe", title: "Aufgabe", value_type: "text", include: true },
      { key: "c1", source: "Wer", title: "Wer", value_type: "participant", include: true },
      { key: "c2", source: "Leer", title: "Leer", value_type: "text", include: false },
    ],
    preview: {
      detected_columns: ["Aufgabe", "Wer", "Leer"],
      resolved_map: { c0: "Aufgabe", c1: "Wer" },
      rows: [{
        index: 0, row_number: 2, action: "create", open_count: 1,
        cells: [
          { column_id: "c0", text: "Zelte", tokens: [] },
          { column_id: "c1", text: "Max Muster", tokens: [{
            text: "Max Muster", status: "ambiguous", id: null, label: null,
            candidates: [{ id: "p-a", label: "Max Muster", inactive: false }, { id: "p-b", label: "Max Muster (2)", inactive: false }],
          }] },
        ],
      }],
      create_count: 1, update_count: 0, open_count: 1, skipped_empty: 0, people_allowed: true, can_create_people: false,
    },
    ...overrides,
  };
}

/** Vorschau wie der Server: mit gesendeten Spalten werden diese zurückgegeben, sonst der Vorschlag. */
async function serverPreview(_path: string, init: { body: FormData }) {
  const spec = JSON.parse(init.body.get("spec") as string);
  const base = suggestion();
  if (!spec.columns) return base;
  return { ...base, columns: spec.columns.map((column: object, index: number) => ({ ...column, key: `c${index}` })) };
}

const onCreated = vi.fn();

function renderDialog() {
  return render(<ListFromFileDialog open onClose={vi.fn()} availableParticipants={[]} availableEvents={[]} onCreated={onCreated} />);
}

async function chooseFile(name = "Ämtli_2027.csv") {
  const input = document.querySelector<HTMLInputElement>('[data-testid="list-from-file-input"]')!;
  await act(async () => {
    fireEvent.change(input, { target: { files: [new File(["x"], name, { type: "text/csv" })] } });
  });
}

function sentSpec(callIndex = -1) {
  const [, init] = apiFetch.mock.calls.at(callIndex)!;
  return JSON.parse((init.body as FormData).get("spec") as string);
}

describe("ListFromFileDialog", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
    onCreated.mockReset();
  });

  it("übernimmt den Vorschlag, lässt Name/Typ/Übernehmen ändern und legt die Liste an", async () => {
    apiFetch.mockImplementation(async (path: string, init: { body: FormData }) =>
      path.endsWith("/preview") ? serverPreview(path, init) : { list_id: "l-1", created: 1, people_created: 0, open_count: 0 }
    );
    renderDialog();
    expect(screen.getByRole("button", { name: "Datei wählen" })).toBeInTheDocument();
    await chooseFile();
    // erster Aufruf ohne Spalten: Vorschlag vom Server
    expect(apiFetch.mock.calls[0][0]).toBe("/api/lists/from-file/preview");
    expect(sentSpec(0)).toEqual({});
    expect(await screen.findByRole("textbox", { name: "Name der Liste" })).toHaveValue("Ämtli 2027");
    expect(screen.getByRole("checkbox", { name: "Spalte «Leer» übernehmen" })).not.toBeChecked();
    expect(screen.getByText("2 von höchstens 20 Spalten übernommen")).toBeInTheDocument();
    expect(screen.getByText("Mehrdeutig – bitte wählen")).toBeInTheDocument();

    // Name ändern lädt keine neue Vorschau, «Übernehmen» schon (mit allen Spalten)
    fireEvent.change(screen.getByRole("textbox", { name: "Name der Spalte «Aufgabe»" }), { target: { value: "Ämtli" } });
    expect(apiFetch).toHaveBeenCalledTimes(1);
    await act(async () => {
      fireEvent.click(screen.getByRole("checkbox", { name: "Spalte «Leer» übernehmen" }));
    });
    expect(apiFetch).toHaveBeenCalledTimes(2);
    expect(sentSpec().columns).toEqual([
      { source: "Aufgabe", title: "Ämtli", value_type: "text", include: true },
      { source: "Wer", title: "Wer", value_type: "participant", include: true },
      { source: "Leer", title: "Leer", value_type: "text", include: true },
    ]);

    // Auswahl bei mehrdeutiger Person geht mit dem Anlegen mit
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Zuordnung für «Max Muster» wählen" }));
    });
    await act(async () => {
      fireEvent.click(await screen.findByRole("option", { name: "Max Muster (2)" }));
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Liste mit 1 Eintrag anlegen" }));
    });
    const [path] = apiFetch.mock.calls.at(-1)!;
    expect(path).toBe("/api/lists/from-file");
    expect(sentSpec()).toMatchObject({ name: "Ämtli 2027", choices: { "0:c1:0": "p-b" }, create_missing_people: false });
    expect(onCreated).toHaveBeenCalledWith(expect.objectContaining({ list_id: "l-1" }));
    expect(toast).toHaveBeenCalledWith(expect.stringContaining("Ämtli 2027"), "success");
  });

  it("sperrt das Anlegen ohne Spalten oder ohne Namen und zeigt Fehler des Servers", async () => {
    apiFetch.mockImplementation(serverPreview);
    renderDialog();
    await chooseFile();
    await screen.findByRole("textbox", { name: "Name der Liste" });
    for (const column of ["Aufgabe", "Wer"]) {
      await act(async () => {
        fireEvent.click(screen.getByRole("checkbox", { name: `Spalte «${column}» übernehmen` }));
      });
    }
    // nach der ersten Abwahl neue Vorschau, ohne Spalte nicht mehr: nur Hinweis
    expect(apiFetch).toHaveBeenCalledTimes(2);
    expect(screen.getAllByText("Übernimm mindestens eine Spalte.").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Liste mit 1 Eintrag anlegen" })).toBeDisabled();

    apiFetch.mockRejectedValueOnce(new ApiError("x", "backend", 400, { code: "tabular_xls_unsupported", message: "x", params: {} }));
    await chooseFile("alt.xls");
    expect(await screen.findByText(/^Alte Excel-Dateien/)).toBeInTheDocument();
  });

  it("schlägt den Listennamen aus dem Dateinamen vor", () => {
    expect(listNameFromFile("Helfer-Liste_2027.xlsx")).toBe("Helfer Liste 2027");
    expect(listNameFromFile("ohne")).toBe("ohne");
  });
});
