import { describe, expect, it } from "vitest";

import { containedImageBox } from "./live-photo-clip";

const box = (clientWidth: number, clientHeight: number, naturalWidth: number, naturalHeight: number, offsetLeft = 0, offsetTop = 0) =>
  containedImageBox({ clientWidth, clientHeight, naturalWidth, naturalHeight, offsetLeft, offsetTop });

describe("containedImageBox", () => {
  it("liefert die sichtbare Fläche eines Hochformat-Fotos in breiter Bühne", () => {
    expect(box(1000, 800, 3024, 4032)).toEqual({ left: 200, top: 0, width: 600, height: 800 });
  });

  it("liefert die sichtbare Fläche eines Querformat-Fotos in hoher Bühne (Smartphone)", () => {
    expect(box(390, 600, 4032, 3024, 0, 10)).toEqual({ left: 0, top: 10 + (600 - 292.5) / 2, width: 390, height: 292.5 });
  });

  it("gibt null zurück, solange das Bild keine Grösse hat", () => {
    expect(box(0, 0, 3024, 4032)).toBeNull();
    expect(box(1000, 800, 0, 0)).toBeNull();
  });
});
