import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ImportStepBar } from "./import-step-bar";

const subtitles = { source: "Dienst oder Gerät wählen", rules: "Tags, Datum, Alben", import: "auf dem Server", report: "Ergebnis je Datei" };

describe("ImportStepBar", () => {
  it("markiert genau den aktuellen Hauptschritt mit aria-current und nennt erledigte Schritte", () => {
    render(<ImportStepBar step="import" subtitles={subtitles} subSteps={null} />);
    const nav = screen.getByRole("navigation", { name: "Schritte des Imports" });
    const items = within(nav).getAllByRole("listitem");
    expect(items).toHaveLength(4);
    expect(items.map((item) => item.getAttribute("aria-current"))).toEqual([null, null, "step", null]);
    // Häkchen ist Dekoration, der Zustand steht als Text für Screenreader da
    expect(items[0]).toHaveTextContent("Quelle (erledigt)");
    expect(items[1]).toHaveTextContent("Regeln & Vorschau (erledigt)");
    expect(items[3]).not.toHaveTextContent("erledigt");
    expect(items[2]).toHaveTextContent("auf dem Server");
  });

  it("zeigt die Unterschritte der Cloud-Quelle als eigene Liste mit aktuellem Unterschritt", () => {
    render(
      <ImportStepBar
        step="source"
        subtitles={subtitles}
        subSteps={{ labels: ["Dienst wählen", "Verbinden", "Ordner wählen", "Auflisten"], current: 2 }}
      />,
    );
    const list = screen.getByRole("list", { name: "Quelle:" });
    const items = within(list).getAllByRole("listitem");
    expect(items.map((item) => item.getAttribute("aria-current"))).toEqual([null, null, "step", null]);
    expect(items[1]).toHaveTextContent("Verbinden (erledigt)");
    expect(items[2]).toHaveTextContent("Ordner wählen");
  });

  it("lässt die Unterschritte ohne Cloud-Quelle weg", () => {
    render(<ImportStepBar step="source" subtitles={subtitles} subSteps={null} />);
    expect(screen.getAllByRole("list")).toHaveLength(1);
  });
});
