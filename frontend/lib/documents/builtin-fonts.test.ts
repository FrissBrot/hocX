import { describe, expect, it } from "vitest";

import studio from "@/lib/documents/test/studio-catalog.generated.json";

import { BUILTIN_FONTS, builtinFont } from "./builtin-fonts";

describe("builtin fonts", () => {
  it("mirror the backend list (builtin_fonts.py, via the generated studio catalog)", () => {
    expect(BUILTIN_FONTS.map((font) => font.family)).toEqual(studio.catalog.fonts);
  });

  it("look up by key or family", () => {
    expect(builtinFont("source_serif_4")?.family).toBe("Source Serif 4");
    expect(builtinFont("Roboto Slab")?.variants).toEqual(["Regular", "Bold"]);
    expect(builtinFont("unbekannt")).toBeUndefined();
  });
});
