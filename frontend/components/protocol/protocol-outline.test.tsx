import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { keepVisibleInScrollParent, OutlineAddItem, ProtocolOutline } from "./protocol-outline";

const items = [
  { id: "a", title: "Begrüssung", summary: "12/15 anwesend" },
  { id: "b", title: "Kasse", summary: "Text" },
  { id: "c", title: "Varia", summary: "", hidden: true },
];

describe("ProtocolOutline", () => {
  it("zeigt Nummer, Titel, Zusammenfassung und markiert den aktiven Punkt", () => {
    const onSelect = vi.fn();
    render(<ProtocolOutline items={items} selectedId="b" canReorder={false} onSelect={onSelect} onReorder={vi.fn()} />);
    const nav = screen.getByRole("navigation", { name: "Gliederung des Protokolls" });
    expect(nav).toHaveTextContent("12/15 anwesend");
    expect(nav).toHaveTextContent("Ausgeblendet");
    const kasse = screen.getByRole("button", { name: /Kasse/ });
    expect(kasse).toHaveAttribute("aria-current", "location");
    fireEvent.click(screen.getByRole("button", { name: /Begrüssung/ }));
    expect(onSelect).toHaveBeenCalledWith("a");
    expect(screen.queryByRole("button", { name: /nach oben/ })).toBeNull();
  });

  it("verschiebt per Alt+Pfeil hinter bzw. vor den Nachbarn", () => {
    const onReorder = vi.fn();
    render(<ProtocolOutline items={items} selectedId={null} canReorder onSelect={vi.fn()} onReorder={onReorder} />);
    const kasse = screen.getAllByRole("button").find((button) => button.classList.contains("protocol-outline-item") && button.textContent?.includes("Kasse"))!;
    fireEvent.keyDown(kasse, { key: "ArrowDown", altKey: true });
    expect(onReorder).toHaveBeenLastCalledWith("b", "c", "after");
    fireEvent.keyDown(kasse, { key: "ArrowUp", altKey: true });
    expect(onReorder).toHaveBeenLastCalledWith("b", "a", "before");
  });
});

describe("OutlineAddItem", () => {
  it("fügt mit Enter hinzu und leert danach das Feld", async () => {
    const onAdd = vi.fn().mockResolvedValue(true);
    render(<OutlineAddItem onAdd={onAdd} />);
    const field = screen.getByRole("textbox", { name: "Traktandum hinzufügen" });
    fireEvent.change(field, { target: { value: "Neues Traktandum" } });
    fireEvent.keyDown(field, { key: "Enter" });
    expect(onAdd).toHaveBeenCalledWith("Neues Traktandum");
    await screen.findByDisplayValue("");
  });
});

describe("Gliederung scrollt mit", () => {
  function rect(top: number, height: number): DOMRect {
    return { top, bottom: top + height, height, left: 0, right: 0, width: 0, x: 0, y: top, toJSON: () => ({}) } as DOMRect;
  }

  /** Spalte von 400 px Höhe (Bildschirm 100–500), Inhalt 2000 px, aktueller Scrollstand `scrollTop`. */
  function pane(scrollTop: number, itemTop: number) {
    const parent = document.createElement("div");
    parent.style.overflowY = "auto";
    Object.defineProperty(parent, "scrollHeight", { value: 2000 });
    Object.defineProperty(parent, "clientHeight", { value: 400 });
    parent.scrollTop = scrollTop;
    parent.getBoundingClientRect = () => rect(100, 400);
    const item = document.createElement("button");
    item.getBoundingClientRect = () => rect(itemTop, 60);
    parent.appendChild(item);
    document.body.appendChild(parent);
    return { parent, item };
  }

  it("lässt den Scrollstand stehen, wenn der aktive Punkt sichtbar ist", () => {
    const { parent, item } = pane(300, 250);
    keepVisibleInScrollParent(item);
    expect(parent.scrollTop).toBe(300);
  });

  it("scrollt nach unten, bis ein Punkt unter dem Rand samt Abstand sichtbar ist", () => {
    const { parent, item } = pane(300, 480); // Unterkante 540, sichtbar bis 500
    keepVisibleInScrollParent(item);
    expect(parent.scrollTop).toBe(300 + 540 - (500 - 48));
  });

  it("scrollt nach oben, wenn der Punkt über dem Rand liegt", () => {
    const { parent, item } = pane(300, 60); // Oberkante 60, sichtbar ab 100
    keepVisibleInScrollParent(item);
    expect(parent.scrollTop).toBe(300 - (100 + 48 - 60));
  });

  it("tut nichts ohne scrollbaren Vorfahren", () => {
    const item = document.createElement("button");
    document.body.appendChild(item);
    expect(() => keepVisibleInScrollParent(item)).not.toThrow();
  });
});
