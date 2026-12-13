import { describe, expect, it } from "vitest";
import { previewDate } from "@/components/task-packages/task-package-labels";

describe("previewDate", () => {
  it("zeigt ein Datum im Format TT.MM.JJJJ", () => {
    expect(previewDate("2026-03-05")).toBe("05.03.2026");
  });

  it("zeigt «—» statt einer leeren Zelle, wenn kein Datum da ist (Vorschau ohne Fälligkeit)", () => {
    expect(previewDate(null)).toBe("—");
    expect(previewDate("")).toBe("—");
  });
});
