import { useState } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ProtocolInlineTitle } from "./protocol-inline-title";

function Harness({ canEdit = true, onSave }: { canEdit?: boolean; onSave: (title: string) => Promise<boolean> }) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState("Lokal");
  return (
    <ProtocolInlineTitle
      title={title}
      canEdit={canEdit}
      editing={editing}
      onEditingChange={setEditing}
      onSave={async (next) => {
        const ok = await onSave(next);
        if (ok) setTitle(next);
        return ok;
      }}
      inputClassName="protocol-doc-block-title-input"
      inputLabel="Titel des Blocks"
      triggerLabel={`Titel «${title}» bearbeiten`}
      wrap={(content) => <h3>{content}</h3>}
    >
      {title}
    </ProtocolInlineTitle>
  );
}

describe("ProtocolInlineTitle", () => {
  it("Klick öffnet das Feld, Enter speichert und gibt den Fokus an den Titel zurück", async () => {
    const onSave = vi.fn().mockResolvedValue(true);
    render(<Harness onSave={onSave} />);
    fireEvent.click(screen.getByRole("button", { name: "Titel «Lokal» bearbeiten" }));
    const field = screen.getByRole("textbox", { name: "Titel des Blocks" });
    expect(field).toHaveValue("Lokal");
    fireEvent.change(field, { target: { value: "  Probelokal  " } });
    fireEvent.keyDown(field, { key: "Enter" });
    expect(onSave).toHaveBeenCalledWith("Probelokal");
    const trigger = await screen.findByRole("button", { name: "Titel «Probelokal» bearbeiten" });
    await waitFor(() => expect(trigger).toHaveFocus());
    expect(screen.getByRole("heading", { level: 3 })).toHaveTextContent("Probelokal");
  });

  it("Enter und F2 auf dem Titel öffnen das Feld; Escape bricht ohne Speichern ab", async () => {
    const onSave = vi.fn().mockResolvedValue(true);
    render(<Harness onSave={onSave} />);
    const trigger = screen.getByRole("button", { name: "Titel «Lokal» bearbeiten" });
    fireEvent.keyDown(trigger, { key: "F2" });
    const field = screen.getByRole("textbox", { name: "Titel des Blocks" });
    fireEvent.change(field, { target: { value: "Anders" } });
    fireEvent.keyDown(field, { key: "Escape" });
    fireEvent.blur(field);
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(onSave).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByRole("button", { name: "Titel «Lokal» bearbeiten" })).toHaveFocus());
  });

  it("Verlassen speichert; ein leerer Titel speichert nichts und behält den bisherigen", async () => {
    const onSave = vi.fn().mockResolvedValue(true);
    render(<Harness onSave={onSave} />);
    fireEvent.click(screen.getByRole("button", { name: /bearbeiten/ }));
    let field = screen.getByRole("textbox");
    fireEvent.change(field, { target: { value: "   " } });
    fireEvent.blur(field);
    expect(onSave).not.toHaveBeenCalled();
    expect(screen.getByRole("heading", { level: 3 })).toHaveTextContent("Lokal");

    fireEvent.click(screen.getByRole("button", { name: /bearbeiten/ }));
    field = screen.getByRole("textbox");
    fireEvent.change(field, { target: { value: "Saal" } });
    fireEvent.blur(field);
    expect(onSave).toHaveBeenCalledWith("Saal");
    await waitFor(() => expect(screen.getByRole("heading", { level: 3 })).toHaveTextContent("Saal"));
  });

  it("lässt das Feld offen, wenn das Speichern scheitert", async () => {
    const onSave = vi.fn().mockResolvedValue(false);
    render(<Harness onSave={onSave} />);
    fireEvent.click(screen.getByRole("button", { name: /bearbeiten/ }));
    const field = screen.getByRole("textbox");
    fireEvent.change(field, { target: { value: "Saal" } });
    fireEvent.keyDown(field, { key: "Enter" });
    await waitFor(() => expect(onSave).toHaveBeenCalled());
    expect(screen.getByRole("textbox")).toHaveValue("Saal");
  });

  it("ohne Recht nur Text, kein Bearbeiten-Hinweis", () => {
    render(<Harness canEdit={false} onSave={vi.fn()} />);
    expect(screen.getByRole("heading", { level: 3 })).toHaveTextContent("Lokal");
    expect(screen.queryByRole("button")).toBeNull();
  });
});
