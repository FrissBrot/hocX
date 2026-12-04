import { describe, expect, it } from "vitest";

import { contrastOnWhite, contrastRatio, darkenForContrast, extractPalette, hexToRgb, isLowContrastPrimary } from "./image-palette";

/** RGBA-Testbild: Liste von [Farbe, Anzahl, Alpha]. */
function pixels(parts: [string, number, number?][]): Uint8ClampedArray {
  const values: number[] = [];
  for (const [hex, count, alpha = 255] of parts) {
    const [r, g, b] = hexToRgb(hex);
    for (let index = 0; index < count; index += 1) values.push(r, g, b, alpha);
  }
  return new Uint8ClampedArray(values);
}

function near(hex: string, target: string, tolerance = 24) {
  const a = hexToRgb(hex);
  const b = hexToRgb(target);
  return a.every((channel, index) => Math.abs(channel - b[index]) <= tolerance);
}

describe("extractPalette", () => {
  it("finds the dominant logo colours, sorted by share, without white, black and transparency", () => {
    const data = pixels([
      ["#FFFFFF", 1800], // Hintergrund
      ["#1F3A6E", 1200],
      ["#22406F", 300], // Kantenglättung/Rauschen der Hauptfarbe
      ["#F5A623", 500],
      ["#000000", 200], // Schwarz (Schrift)
      ["#E4002B", 900, 40], // fast durchsichtig: zählt nicht
      ["#2E6B45", 3], // Einzelpixel unter der Mindestschwelle
    ]);
    const palette = extractPalette(data);
    expect(palette).toHaveLength(2);
    expect(near(palette[0], "#1F3A6E")).toBe(true);
    expect(near(palette[1], "#F5A623")).toBe(true);
  });

  it("drops anti-aliasing halos between a colour and the white background", () => {
    const data = pixels([
      ["#FFFFFF", 1000],
      ["#6B2D8F", 800],
      ["#7D479D", 150], // Kante: Violett mit etwa 13 % Weiss
      ["#B596C7", 100], // Kante: Violett mit 50 % Weiss
      ["#F5D90A", 400],
    ]);
    const palette = extractPalette(data);
    expect(palette).toHaveLength(2);
    expect(near(palette[0], "#6B2D8F")).toBe(true);
    expect(near(palette[1], "#F5D90A")).toBe(true);
  });

  it("merges very similar colours and respects the maximum", () => {
    const data = pixels([
      ["#B91C1C", 400],
      ["#BC1F1F", 400],
      ["#1D4ED8", 300],
      ["#047857", 300],
      ["#6D28D9", 300],
      ["#C2410C", 300],
      ["#A21CAF", 300],
      ["#0E7490", 300],
      ["#4D7C0F", 300],
    ]);
    const palette = extractPalette(data, { max: 6 });
    expect(palette.length).toBe(6);
    expect(near(palette[0], "#BA1E1E")).toBe(true);
    expect(new Set(palette).size).toBe(palette.length);
  });

  it("returns nothing for an empty, white or transparent image", () => {
    expect(extractPalette(new Uint8ClampedArray())).toEqual([]);
    expect(extractPalette(pixels([["#FFFFFF", 100], ["#FAFAFA", 100]]))).toEqual([]);
    expect(extractPalette(pixels([["#1F3A6E", 100, 0]]))).toEqual([]);
  });
});

describe("contrast", () => {
  it("computes WCAG contrast ratios", () => {
    expect(contrastRatio("#FFFFFF", "#000000")).toBeCloseTo(21, 5);
    expect(contrastOnWhite("#767676")).toBeCloseTo(4.54, 1);
    expect(isLowContrastPrimary("#1F3A6E")).toBe(false);
    expect(isLowContrastPrimary("#F5D90A")).toBe(true);
  });

  it("darkens a light colour just enough for 3:1 on white", () => {
    const darker = darkenForContrast("#F5A623");
    expect(contrastOnWhite(darker)).toBeGreaterThanOrEqual(3);
    expect(contrastOnWhite(darker)).toBeLessThan(3.4);
    // gleicher Farbton: Rot bleibt der grösste, Blau der kleinste Kanal
    const [r, g, b] = hexToRgb(darker);
    expect(r).toBeGreaterThan(g);
    expect(g).toBeGreaterThan(b);
    expect(darkenForContrast("#1F3A6E")).toBe("#1F3A6E");
  });
});
