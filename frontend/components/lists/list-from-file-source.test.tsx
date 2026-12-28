import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn() }));
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: apiFetch };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

import { ApiError } from "@/lib/api/client";
import { appendSource, type ListFromFilePreview } from "@/lib/lists/list-import";

import { ListFromFileDialog } from "./list-from-file-dialog";

/** 1.20 (T1-T3): «In hocX übernehmen» aus «Dateien» - Quelle über die Datei-ID, Blatt/Kopfzeile, Hinweise, Zielvorschlag. */
function preview(overrides: Partial<ListFromFilePreview> = {}): ListFromFilePreview {
  return {
    max_columns: 20,
    columns: [{ key: "c0", source: "Artikel", title: "Artikel", value_type: "text", include: true }],
    preview: {
      detected_columns: ["Artikel"], resolved_map: { c0: "Artikel" },
      rows: [{ index: 0, row_number: 4, action: "create", open_count: 0, cells: [{ column_id: "c0", text: "Zelt", tokens: [] }] }],
      create_count: 1, update_count: 0, open_count: 0, skipped_empty: 0, people_allowed: true, can_create_people: false,
      reading: {
        sheets: [{ name: "Material", rows: 12 }, { name: "Helfer", rows: 3 }], sheet_index: 0, header_row: 3, suggested_header_row: 3,
        notes: [{ code: "formulas_empty", count: 2, columns: ["Summe"] }],
      },
      source_file: { id: "f-1", name: "material.xlsx", version: 2, level: 1, imported_lists: [{ id: "l-9", name: "Material alt", imported_at: "2026-12-20T10:00:00Z", active: true }] },
    },
    target_suggestion: { target: "events", reason: "date_title" },
    classification: 1,
    ...overrides,
  };
}

describe("ListFromFileDialog mit Quelle aus «Dateien»", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
  });

  it("sendet die Datei-ID statt einer Datei, zeigt Blatt, Hinweise, «schon übernommen» und den Zielvorschlag", async () => {
    apiFetch.mockResolvedValue(preview());
    const onAppend = vi.fn();
    const onTarget = vi.fn();
    await act(async () => {
      render(
        <ListFromFileDialog open onClose={vi.fn()} availableParticipants={[]} availableEvents={[]} onCreated={vi.fn()}
          initialSource={{ kind: "stored", id: "f-1", name: "material.xlsx" }} onAppend={onAppend} onTarget={onTarget} />,
      );
    });
    const body = apiFetch.mock.calls[0][1].body as FormData;
    expect(body.get("stored_file_id")).toBe("f-1");
    expect(body.get("file")).toBeNull();
    expect(await screen.findByRole("textbox", { name: "Name der Liste" })).toHaveValue("material");
    expect(screen.getByText(/Formeln ohne gespeichertes Ergebnis \(Summe\)/)).toBeInTheDocument();
    expect(screen.getByText("Version 2", { exact: false })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Einträge ergänzen" }));
    expect(onAppend).toHaveBeenCalledWith("l-9", { kind: "stored", id: "f-1", name: "material.xlsx" }, { sheet: null, headerRow: null });
    fireEvent.click(screen.getByRole("button", { name: "Als Termine übernehmen" }));
    expect(onTarget).toHaveBeenCalledWith("events", { kind: "stored", id: "f-1", name: "material.xlsx" });

    // anderes Blatt: neue Vorschau mit sheet=1, Kopfzeile wieder vorgeschlagen
    await act(async () => {
      fireEvent.change(screen.getByRole("combobox", { name: "Tabellenblatt" }), { target: { value: "1" } });
    });
    const next = apiFetch.mock.calls.at(-1)![1].body as FormData;
    expect(next.get("sheet")).toBe("1");
    expect(next.get("header_row")).toBeNull();
  });

  it("wartet auf die Umwandlung einer .ods-Datei und fragt erneut", async () => {
    vi.useFakeTimers();
    apiFetch
      .mockRejectedValueOnce(new ApiError("pending", "conflict", 409, { code: "tabular_conversion_pending", message: "x", params: {} }))
      .mockResolvedValueOnce(preview({ target_suggestion: { target: "list", reason: "default" } }));
    await act(async () => {
      render(<ListFromFileDialog open onClose={vi.fn()} availableParticipants={[]} availableEvents={[]} onCreated={vi.fn()}
        initialSource={{ kind: "stored", id: "f-2", name: "alt.ods" }} />);
    });
    expect(screen.getByText(/wandelt die alte Excel/)).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4100);
    });
    expect(apiFetch).toHaveBeenCalledTimes(2);
    vi.useRealTimers();
  });

  it("appendSource schreibt genau eine Quelle und die Lesewahl", () => {
    const rows = appendSource(new FormData(), { kind: "rows", rows: [["A"], ["1"]], name: "" }, { sheet: null, headerRow: 2 });
    expect(rows.get("rows")).toBe(JSON.stringify([["A"], ["1"]]));
    expect(rows.get("header_row")).toBe("2");
    expect(rows.get("stored_file_id")).toBeNull();
  });
});
