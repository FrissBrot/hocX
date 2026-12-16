import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ConfirmProvider, useConfirm, type ConfirmOptions } from "./confirm-context";

function Trigger({ options, onResult }: { options: ConfirmOptions; onResult: (ok: boolean) => void }) {
  const confirm = useConfirm();
  return <button type="button" onClick={() => void confirm(options).then(onResult)}>öffnen</button>;
}

// Bestätigung S (1.17, Design «Popups im Editor»): Symbol im Ton, Schliessen-Knopf, Abbrechen als Nebenknopf
describe("ConfirmDialog", () => {
  it("zeigt das Symbol im Ton und bricht über den Schliessen-Knopf ab", async () => {
    const results: boolean[] = [];
    render(
      <ConfirmProvider>
        <Trigger options={{ title: "Block löschen?", message: "Weg ist weg.", tone: "danger", icon: "delete", confirmLabel: "Block löschen" }} onResult={(ok) => results.push(ok)} />
      </ConfirmProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "öffnen" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Block löschen?" });
    expect(dialog).toHaveClass("confirm-danger");
    expect(dialog.querySelector(".confirm-icon svg")).not.toBeNull();
    expect(screen.getByRole("button", { name: "Abbrechen" })).toHaveClass("button-secondary");
    expect(screen.getByRole("button", { name: "Block löschen" })).toHaveClass("button-danger");
    fireEvent.click(screen.getByRole("button", { name: "Schliessen" }));
    await waitFor(() => expect(results).toEqual([false]));
  });
});
