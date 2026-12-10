import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { DocumentAsset } from "@/lib/documents/api";

import { AssetPicker } from "./asset-picker";

vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

function asset(id: string, name: string, category: DocumentAsset["category"]): DocumentAsset {
  return { id, kind: "image", category, name, original_name: null, mime_type: "image/png", file_size_bytes: 1, width_px: 1, height_px: 1, font_family: null, content_url: `/a/${id}`, created_at: "" };
}

describe("AssetPicker", () => {
  // Studio P2 (Zustand 15): Suche im Dialog «Bild wählen», zusätzlich zu den Kategorien
  it("filters images by name within the chosen category", () => {
    const onPick = vi.fn();
    render(
      <AssetPicker
        open
        onClose={() => undefined}
        assets={[asset("1", "Logo farbig", "logo"), asset("2", "Logo weiss", "logo"), asset("3", "Wasserzeichen Berg", "watermark")]}
        onAssetsChange={() => undefined}
        onPick={onPick}
        canUpload={false}
      />
    );
    fireEvent.change(screen.getByRole("textbox", { name: "Bilder suchen" }), { target: { value: "weiss" } });
    expect(screen.getByRole("button", { name: /Logo weiss/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Logo farbig/ })).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox", { name: "Bilder suchen" }), { target: { value: "gibt es nicht" } });
    expect(screen.getByText("Keine Treffer für «gibt es nicht».")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox", { name: "Bilder suchen" }), { target: { value: "berg" } });
    fireEvent.click(screen.getByRole("button", { name: /Wasserzeichen Berg/ }));
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ id: "3" }));
  });
});
