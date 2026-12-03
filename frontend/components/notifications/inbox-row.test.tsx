import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { InboxItem } from "@/types/api";

import { InboxRow } from "./inbox-row";

// Design-Sichtprüfung 1.12: Zeilenaktion als Rahmenknopf rechts («Pendenz öffnen» …), technisch Teil
// des Zeilenlinks - ein Tab-Halt für den Eintrag, dazu nur der Gelesen-Knopf.

const ITEM: InboxItem = {
  id: "i1", category: "todo_new", kind: "todo.assigned", subject_type: "todo", subject_ref: "t-1", title: "Lagerbudget",
  params: {}, count: 1, created_at: new Date().toISOString(), updated_at: new Date().toISOString(), read: false, resolved: false,
};

function renderRow(compact = false) {
  return render(
    <ul>
      <InboxRow item={ITEM} compact={compact} onOpen={vi.fn()} onToggleRead={vi.fn()} />
    </ul>
  );
}

describe("InboxRow", () => {
  it("zeigt die Aktion rechts als Teil des Links (ein Tab-Halt)", () => {
    const { container } = renderRow();
    const link = screen.getByRole("link", { name: /Lagerbudget/ });
    const action = container.querySelector(".inbox-row-action") as HTMLElement;
    expect(action).toHaveTextContent("Pendenz öffnen");
    expect(link.contains(action)).toBe(true);
    expect(action).toHaveAttribute("aria-hidden", "true");
    // Tab-Halte der Zeile: Link und Gelesen-Knopf, kein eigener Aktionsknopf
    const row = container.querySelector("li") as HTMLElement;
    expect(within(row).getAllByRole("link")).toHaveLength(1);
    expect(within(row).getAllByRole("button")).toHaveLength(1);
  });

  it("zeigt in der Glocke (kompakt) keine Aktion", () => {
    const { container } = renderRow(true);
    expect(container.querySelector(".inbox-row-action")).toBeNull();
  });
});
