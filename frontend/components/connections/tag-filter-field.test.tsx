import { act, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TagFilterField } from "@/components/connections/tag-filter-field";

function Harness({ preview, initial = [] as string[] }: { preview?: (tags: string[]) => Promise<number>; initial?: string[] }) {
  const [value, setValue] = useState<string[]>(initial);
  return <TagFilterField label="Nur mit diesen Tags" options={["Lager", "Vorstand"]} value={value} onChange={setValue} preview={preview} previewKind="events" />;
}

afterEach(() => {
  vi.useRealTimers();
});

describe("TagFilterField", () => {
  it("wählt Tags per Tastatur und entfernt sie über den eigenen Knopf", async () => {
    render(<Harness />);
    const trigger = screen.getByRole("button", { name: "Nur mit diesen Tags" });
    expect(trigger).toHaveTextContent("Alle (keine Einschränkung)");
    expect(screen.getByText("Ohne Auswahl kommt alles.")).toBeInTheDocument();

    // SearchableMultiSelect-Vertrag: Enter öffnet, Fokus im Suchfeld, Pfeile + Enter wählen
    fireEvent.keyDown(trigger, { key: "Enter" });
    fireEvent.click(trigger);
    const search = await screen.findByRole("combobox");
    fireEvent.change(search, { target: { value: "vor" } });
    fireEvent.keyDown(search, { key: "Enter" });
    fireEvent.keyDown(search, { key: "Escape" });

    const remove = await screen.findByRole("button", { name: "Tag «Vorstand» entfernen" });
    expect(screen.getByText("Es kommt, was mindestens einen dieser Tags trägt.")).toBeInTheDocument();
    remove.focus();
    fireEvent.click(remove);
    expect(screen.queryByRole("button", { name: "Tag «Vorstand» entfernen" })).not.toBeInTheDocument();
  });

  it("zeigt die Vorschau «x passen» entprellt und behält verschwundene Tags wählbar", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const preview = vi.fn().mockResolvedValue(3);
    render(<Harness preview={preview} initial={["Alt"]} />);
    await act(async () => {
      vi.advanceTimersByTime(300);
    });
    expect(preview).toHaveBeenCalledWith(["Alt"]);
    expect(await screen.findByText("Zurzeit passen 3 Termine")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Tag «Alt» entfernen" })).toBeInTheDocument();
  });
});
