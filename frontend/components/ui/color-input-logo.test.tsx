import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

// Bild laden/Canvas gibt es in jsdom nicht: Palette und Pixel fest vorgeben
vi.mock("@/lib/color/use-image-palette", () => ({
  isPaletteSourceAllowed: (url: string | null | undefined) => Boolean(url),
  useLogoPaletteSource: () => null,
  useImagePalette: (url: string | null | undefined) => (url ? ["#1F3A6E", "#F5D90A"] : []),
  // 2×1 Pixel: links Rot, rechts Grün
  loadImagePixels: () => Promise.resolve({ width: 2, height: 1, data: new Uint8ClampedArray([200, 30, 30, 255, 20, 160, 60, 255]) }),
}));

import { ColorInput } from "./color-input";

function open(props: Partial<Parameters<typeof ColorInput>[0]> = {}) {
  const onChange = vi.fn();
  render(<ColorInput value="#336699" aria-label="Hauptfarbe" onChange={onChange} suggestionsFromImage="/api/tenants/x/profile-image" {...props} />);
  fireEvent.click(screen.getByRole("button", { name: "Hauptfarbe" }));
  return { onChange, dialog: screen.getByRole("dialog", { name: "Hauptfarbe" }) };
}

afterEach(() => {
  delete (window as unknown as { EyeDropper?: unknown }).EyeDropper;
});

describe("ColorInput: Farben aus dem Logo", () => {
  it("shows logo suggestions and applies one", () => {
    const { onChange, dialog } = open();
    const group = within(dialog).getByRole("group", { name: "Aus eurem Logo" });
    fireEvent.click(within(group).getByRole("button", { name: "Logofarbe #1F3A6E" }));
    expect(onChange).toHaveBeenLastCalledWith("#1F3A6E");
  });

  it("marks low-contrast suggestions and offers a darker shade", () => {
    const { onChange, dialog } = open({ value: "#F5D90A", contrastHint: true });
    expect(within(dialog).getByRole("button", { name: "Logofarbe #F5D90A, wenig Kontrast zu Weiss" })).toBeInTheDocument();
    expect(within(dialog).getByText(/Wenig Kontrast zu Weiss/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: /Abgedunkelt verwenden/ }));
    const darker = onChange.mock.calls.at(-1)![0] as string;
    expect(darker).toMatch(/^#[0-9A-F]{6}$/);
    expect(darker).not.toBe("#F5D90A");
  });

  it("has no logo section without an image", () => {
    const { dialog } = open({ suggestionsFromImage: null });
    expect(within(dialog).queryByRole("group", { name: "Aus eurem Logo" })).toBeNull();
    expect(within(dialog).queryByRole("button", { name: "Farbe aus dem Logo wählen" })).toBeNull();
  });
});

describe("ColorInput: Pipette", () => {
  it("hides the eyedropper without browser support", () => {
    const { dialog } = open();
    expect(within(dialog).queryByRole("button", { name: "Farbe vom Bildschirm aufnehmen" })).toBeNull();
  });

  it("takes the colour from the EyeDropper API", async () => {
    (window as unknown as { EyeDropper: unknown }).EyeDropper = class {
      open() {
        return Promise.resolve({ sRGBHex: "#aabbcc" });
      }
    };
    const { onChange, dialog } = open();
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Farbe vom Bildschirm aufnehmen" }));
    });
    expect(onChange).toHaveBeenLastCalledWith("#AABBCC");
  });

  it("keeps the colour when the eyedropper is cancelled (Esc)", async () => {
    (window as unknown as { EyeDropper: unknown }).EyeDropper = class {
      open() {
        return Promise.reject(new DOMException("aborted", "AbortError"));
      }
    };
    const { onChange, dialog } = open();
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Farbe vom Bildschirm aufnehmen" }));
    });
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Hauptfarbe" })).toBeInTheDocument();
  });
});

describe("ColorInput: Farbe aus dem Logo aufnehmen (Tastatur)", () => {
  it("moves with arrow keys and takes the pixel with Enter", async () => {
    const { onChange, dialog } = open();
    const toggle = within(dialog).getByRole("button", { name: "Farbe aus dem Logo wählen" });
    fireEvent.click(toggle);
    const area = await within(dialog).findByRole("group", { name: "Farbe aus dem Logo wählen" });
    await waitFor(() => expect(area).toHaveFocus());
    // Start in der Mitte (x = 1, Grün); Pfeil links auf Rot
    fireEvent.keyDown(area, { key: "ArrowLeft" });
    fireEvent.keyDown(area, { key: "Enter" });
    expect(onChange).toHaveBeenLastCalledWith("#C81E1E");
    expect(within(dialog).queryByRole("group", { name: "Farbe aus dem Logo wählen" })).toBeNull();
    expect(toggle).toHaveFocus();
  });

  it("cancels with Escape without a change and keeps the picker open", async () => {
    const { onChange, dialog } = open();
    const toggle = within(dialog).getByRole("button", { name: "Farbe aus dem Logo wählen" });
    fireEvent.click(toggle);
    const area = await within(dialog).findByRole("group", { name: "Farbe aus dem Logo wählen" });
    await waitFor(() => expect(area).toHaveFocus());
    fireEvent.keyDown(area, { key: "Escape" });
    expect(onChange).not.toHaveBeenCalled();
    expect(within(dialog).queryByRole("group", { name: "Farbe aus dem Logo wählen" })).toBeNull();
    expect(screen.getByRole("dialog", { name: "Hauptfarbe" })).toBeInTheDocument();
    expect(toggle).toHaveFocus();
  });
});
