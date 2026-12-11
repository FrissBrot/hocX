import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ImportFormatExample } from "./import-format-example";

const columns = [
  { name: "Aufgabe", type: "Freier Text", format: "Beliebiger Text", required: true },
  { name: "Verantwortlich", type: "Ein Teilnehmer", format: "Eine Person", required: false },
];

describe("ImportFormatExample", () => {
  it("klappt per Tastatur auf, zeigt Format und Beispielzeilen und lädt beim Öffnen", () => {
    const onOpen = vi.fn();
    render(<ImportFormatExample columns={columns} exampleRows={[["Zelte", "Anna Muster"]]} onOpen={onOpen} />);
    const summary = screen.getByText("Beispiel anzeigen");
    expect(summary.tagName).toBe("SUMMARY");
    const details = summary.closest("details")!;
    details.open = true;
    fireEvent(details, new Event("toggle"));
    expect(onOpen).toHaveBeenCalled();
    expect(screen.getByText("Beliebiger Text")).toBeInTheDocument();
    expect(screen.getByText("Ja")).toBeInTheDocument();
    expect(screen.getByText("Anna Muster")).toBeInTheDocument();
  });

  it("bietet die Beispieldatei als Excel und CSV an", async () => {
    const onDownload = vi.fn(async () => undefined);
    render(<ImportFormatExample columns={columns} exampleRows={[]} onDownload={onDownload} />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Beispieldatei herunterladen (CSV)" }));
    });
    expect(onDownload).toHaveBeenCalledWith("csv");
    expect(screen.getByRole("button", { name: "Beispieldatei herunterladen (Excel)" })).toBeEnabled();
  });
});
