// Gesperrtes Feld (1.13.1): nicht anklick-/fokussierbar, Wert sichtbar und markierbar,
// Screenreader lesen Feldname, Wert, «gesperrt» und den Sperrgrund.
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LockedField } from "./locked-field";

function mount(value: string | null = "Anna") {
  render(
    <div>
      <p id="reason">Verwaltet über jubla.db</p>
      <button type="button">vorher</button>
      <LockedField label="Vorname" value={value} reasonId="reason" testId="locked" />
      <button type="button">nachher</button>
    </div>
  );
  return screen.getByTestId("locked");
}

describe("LockedField", () => {
  it("zeigt den Wert als Text, kein Eingabefeld", () => {
    const field = mount();
    expect(screen.getByText("Anna")).toBeVisible();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(field.querySelector("input, textarea, select, [contenteditable]")).toBeNull();
  });

  it("Gruppe mit Feldname, «gesperrt» und Sperrgrund als Beschreibung", () => {
    mount();
    const group = screen.getByRole("group", { name: "Vorname" });
    expect(group).toHaveAccessibleDescription("Verwaltet über jubla.db");
    expect(group).toHaveTextContent("Anna");
    expect(group).toHaveTextContent("gesperrt");
    expect(group.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
  });

  it("Klick fokussiert nichts; nichts darin ist per Tab erreichbar", () => {
    const field = mount();
    const before = screen.getByRole("button", { name: "vorher" });
    before.focus();
    fireEvent.mouseDown(screen.getByText("Anna"));
    fireEvent.click(screen.getByText("Anna"));
    expect(field.contains(document.activeElement)).toBe(false);
    field.focus();
    expect(field).not.toHaveFocus();
    // Tab-Reihenfolge: nach «vorher» kommt direkt «nachher»
    const focusable = Array.from(document.querySelectorAll<HTMLElement>("a[href], button:not([disabled]), input, textarea, select, [tabindex]"))
      .filter((element) => element.tabIndex >= 0);
    expect(focusable.map((element) => element.textContent)).toEqual(["vorher", "nachher"]);
  });

  it("leerer Wert: «Keine Angabe»", () => {
    mount(null);
    expect(screen.getByRole("group", { name: "Vorname" })).toHaveTextContent("Keine Angabe");
  });
});
