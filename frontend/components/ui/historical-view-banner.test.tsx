import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { HistoricalEditConfirmModal, HistoricalViewBanner } from "./historical-view-banner";

describe("Historische Ansicht freischalten (1.13, «Abgeschlossene Daten ändern»)", () => {
  it("zeigt den Knopf nur mit dem Recht", () => {
    const { rerender } = render(
      <HistoricalViewBanner cycleConfigName="Vereinsjahr" cycleYear={2024} isEdited={false} editUnlocked={false} canUnlock={false} onRequestUnlock={vi.fn()} />
    );
    expect(screen.queryByRole("button", { name: /freischalten/i })).not.toBeInTheDocument();
    rerender(<HistoricalViewBanner cycleConfigName="Vereinsjahr" cycleYear={2024} isEdited={false} editUnlocked={false} canUnlock onRequestUnlock={vi.fn()} />);
    expect(screen.getByRole("button", { name: /freischalten/i })).toBeInTheDocument();
  });

  it("verlangt eine Begründung; Escape bricht ab", async () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    render(<HistoricalEditConfirmModal open onCancel={onCancel} onConfirm={onConfirm} />);
    const field = screen.getByRole("textbox", { name: /^Begründung/ });
    expect(field).toHaveFocus();
    const submit = screen.getAllByRole("button").find((button) => button.getAttribute("type") === "submit")!;
    expect(submit).toBeDisabled();
    fireEvent.change(field, { target: { value: " Tippfehler korrigiert " } });
    await act(async () => { fireEvent.click(submit); });
    expect(onConfirm).toHaveBeenCalledWith("Tippfehler korrigiert");
    await act(async () => { fireEvent.keyDown(window, { key: "Escape" }); });
    expect(onCancel).toHaveBeenCalled();
  });
});
