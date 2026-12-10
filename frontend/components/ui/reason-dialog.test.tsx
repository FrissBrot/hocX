import { act, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { useReasonDialog } from "./reason-dialog";

function Harness() {
  const { requestReason, dialog } = useReasonDialog();
  const [result, setResult] = useState<string>("–");
  return (
    <>
      <button type="button" onClick={async () => setResult(String(await requestReason({ title: "Wiedereröffnen", confirmLabel: "Öffnen", tone: "danger" })))}>
        start
      </button>
      <output>{result}</output>
      {dialog}
    </>
  );
}

describe("useReasonDialog (Tastaturvertrag: Fokus im Feld, Escape bricht ab)", () => {
  it("verlangt mindestens drei Zeichen und liefert die getrimmte Begründung", async () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "start" }));
    const field = await screen.findByRole("textbox", { name: /^Begründung/ });
    expect(field).toHaveFocus();
    const confirm = screen.getByRole("button", { name: "Öffnen" });
    fireEvent.change(field, { target: { value: " a " } });
    expect(confirm).toBeDisabled();
    fireEvent.change(field, { target: { value: "  Beleg vergessen " } });
    expect(confirm).toBeEnabled();
    await act(async () => { fireEvent.click(confirm); });
    expect(await screen.findByText("Beleg vergessen")).toBeInTheDocument();
  });

  it("Escape bricht ab und liefert null", async () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "start" }));
    const field = await screen.findByRole("textbox", { name: /^Begründung/ });
    await act(async () => { fireEvent.keyDown(field, { key: "Escape" }); });
    expect(await screen.findByText("null")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: /^Begründung/ })).not.toBeInTheDocument();
  });
});
