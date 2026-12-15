import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ConfirmProvider } from "@/contexts/confirm-context";
import type { ConflictChoice } from "@/lib/collab/field-conflict";

import { useConflictChoice } from "./use-conflict-choice";

// Tastaturvertrag des Konfliktdialogs (User-Entscheid Collaboration 1.7): Standard ist die fremde
// Fassung; die eigene zu übernehmen braucht eine bewusste Wahl.
function Fixture({ onResult, changedBy = "Andrea" as string | null }: { onResult: (value: ConflictChoice) => void; changedBy?: string | null }) {
  const ask = useConflictChoice();
  return (
    <button
      type="button"
      onClick={async () =>
        onResult(await ask({ subject: "todo", conflict: { fields: ["task"], current: { task: "Kohle holen" }, changedBy }, mine: { task: "Grill holen" } }))
      }
    >
      Speichern
    </button>
  );
}

async function open(onResult: (value: ConflictChoice) => void, changedBy: string | null = "Andrea") {
  render(
    <ConfirmProvider>
      <Fixture onResult={onResult} changedBy={changedBy} />
    </ConfirmProvider>
  );
  const opener = screen.getByRole("button", { name: "Speichern" });
  opener.focus();
  await act(async () => {
    fireEvent.click(opener);
  });
  const dialog = screen.getByRole("alertdialog");
  return {
    opener,
    dialog,
    keep: within(dialog).getByRole("button", { name: changedBy ? `Fassung von ${changedBy} behalten` : "Andere Fassung behalten" }),
    mine: within(dialog).getByRole("button", { name: "Meine übernehmen" }),
  };
}

describe("Konfliktdialog «Fassung von X behalten» / «Meine übernehmen»", () => {
  it("zeigt beide Fassungen und startet auf «Fassung von X behalten»", async () => {
    const { dialog, keep, mine } = await open(vi.fn());
    expect(within(dialog).getByText("Gleichzeitig geändert")).toBeTruthy();
    expect(dialog.textContent).toContain("Andrea hat diese Pendenz inzwischen auch geändert");
    expect(dialog.textContent).toContain("Fassung von Andrea: Kohle holen");
    expect(dialog.textContent).toContain("Deine Fassung: Grill holen");
    expect(keep).toHaveFocus();
    // Die eigene Fassung überschreibt fremde Arbeit: eigener Knopf, als heikel gekennzeichnet
    expect(mine.className).toContain("button-danger");
    // Zwei Entscheid-Knöpfe; das Schliessen-Kreuz (nur Maus, tabIndex -1) gehört nicht zur Entscheidung
    expect(dialog.querySelectorAll(".confirm-actions button")).toHaveLength(2);
  });

  it("Enter (Standardknopf) behält die fremde Fassung und gibt den Fokus zurück", async () => {
    const onResult = vi.fn();
    const { opener, keep } = await open(onResult);
    // Enter auf einem fokussierten Knopf löst im Browser dessen Klick aus
    expect(document.activeElement).toBe(keep);
    await act(async () => {
      fireEvent.click(document.activeElement as HTMLElement);
    });
    expect(onResult).toHaveBeenCalledWith("theirs");
    expect(opener).toHaveFocus();
  });

  it("Escape behält die fremde Fassung", async () => {
    const onResult = vi.fn();
    const { keep } = await open(onResult);
    await act(async () => {
      fireEvent.keyDown(keep, { key: "Escape" });
    });
    expect(onResult).toHaveBeenCalledWith("theirs");
  });

  it("«Meine übernehmen» gilt nur nach ausdrücklicher Wahl; Tab bleibt im Dialog", async () => {
    const onResult = vi.fn();
    const { keep, mine } = await open(onResult);
    fireEvent.keyDown(keep, { key: "Tab", shiftKey: true });
    expect(mine).toHaveFocus();
    fireEvent.keyDown(mine, { key: "Tab" });
    expect(keep).toHaveFocus();
    expect(onResult).not.toHaveBeenCalled();
    await act(async () => {
      fireEvent.click(mine);
    });
    expect(onResult).toHaveBeenCalledWith("mine");
  });

  it("ohne bekannten Namen: neutrale Beschriftung", async () => {
    const { dialog, keep } = await open(vi.fn(), null);
    expect(dialog.textContent).toContain("Jemand anderes hat diese Pendenz inzwischen auch geändert");
    expect(dialog.textContent).toContain("Andere Fassung: Kohle holen");
    expect(keep).toHaveFocus();
  });
});
