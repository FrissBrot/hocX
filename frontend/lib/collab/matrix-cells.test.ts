import { describe, expect, it } from "vitest";

import { keepDirtyMatrixCells, matrixCellKey, matrixCellText, sameMatrixCell, storedMatrixCell, withMatrixCell } from "@/lib/collab/matrix-cells";

const config = {
  title: "Ämtli",
  columns: [
    { id: "c1", row_values: { r1: { text_value: "Anna" } } },
    { id: "c2", values: { r1: { text_value: "alt" } } },
  ],
};

describe("Matrixzellen", () => {
  it("liest die gespeicherte Zelle aus neuem und altem Schema", () => {
    expect(storedMatrixCell(config, "c1", "r1")).toEqual({ text_value: "Anna" });
    expect(storedMatrixCell(config, "c2", "r1")).toEqual({ text_value: "alt" });
    expect(storedMatrixCell(config, "c1", "r9")).toEqual({});
    expect(storedMatrixCell(config, "weg", "r1")).toEqual({});
  });

  it("ersetzt genau eine Zelle und schreibt im neuen Schema", () => {
    const next = withMatrixCell(config, "c2", "r2", { text_value: "neu" });
    expect(next.columns[1]).toEqual({ id: "c2", row_values: { r1: { text_value: "alt" }, r2: { text_value: "neu" } } });
    expect(next.columns[0]).toBe(config.columns[0]);
    expect(withMatrixCell(config, "weg", "r1", {})).toBe(config);
  });

  it("behält eigene ungespeicherte Zellen, wenn der Serverstand übernommen wird", () => {
    const local = withMatrixCell(config, "c1", "r2", { text_value: "tippe gerade" });
    const server = withMatrixCell(config, "c2", "r1", { text_value: "von Beat" });
    const merged = keepDirtyMatrixCells("b1", server, local, [matrixCellKey("b1", "c1", "r2"), matrixCellKey("anderer-block", "c2", "r1")]);
    expect(storedMatrixCell(merged, "c1", "r2")).toEqual({ text_value: "tippe gerade" });
    expect(storedMatrixCell(merged, "c2", "r1")).toEqual({ text_value: "von Beat" });
  });

  it("vergleicht Zellen unabhängig von der Schlüsselreihenfolge", () => {
    expect(sameMatrixCell({ a: 1, b: [1, { c: 2, d: 3 }] }, { b: [1, { d: 3, c: 2 }], a: 1 })).toBe(true);
    expect(sameMatrixCell({ text_value: "a" }, { text_value: "b" })).toBe(false);
    expect(sameMatrixCell(undefined, {})).toBe(true);
  });

  it("zeigt den Text einer Zelle für den Konfliktdialog", () => {
    expect(matrixCellText({ text_value: " Grill \n holen " })).toBe("Grill holen");
    expect(matrixCellText({ participant_id: "x" })).toBe("");
  });
});
