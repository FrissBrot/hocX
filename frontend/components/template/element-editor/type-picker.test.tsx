import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { FinesProvider } from "@/lib/fines";
import type { SessionInfo } from "@/types/api";
import { TypePickerModal } from "./type-picker";

// Bussen ein-/ausschaltbar (1.15): bei «aus» bietet die Typauswahl keine Bussenliste an.
function session(features: string[]) {
  return { current_tenant: { enabled_features: features, read_only_features: [] } } as unknown as Pick<SessionInfo, "current_tenant">;
}

function renderPicker(features: string[]) {
  render(
    <FinesProvider session={session(features)}>
      <TypePickerModal open activeTypeId={1} onPick={vi.fn()} onClose={vi.fn()} />
    </FinesProvider>
  );
}

describe("TypePickerModal", () => {
  it("offers the fine list while the fines system is on", () => {
    renderPicker(["finance", "fines"]);
    expect(screen.getByRole("button", { name: /Bussenliste/ })).toBeInTheDocument();
  });

  it("hides the fine list when the fines system is switched off", () => {
    renderPicker(["finance"]);
    expect(screen.queryByRole("button", { name: /Bussenliste/ })).not.toBeInTheDocument();
    // Übrige Typen bleiben wählbar
    expect(screen.getAllByRole("button", { name: /Text/ }).length).toBeGreaterThan(0);
  });
});
