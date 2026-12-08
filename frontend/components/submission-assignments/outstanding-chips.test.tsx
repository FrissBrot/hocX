import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { OutstandingChips } from "./outstanding-chips";
import type { AssignmentSummary } from "@/types/api";

const summary: AssignmentSummary = {
  submitted: 1, closed: 0, quarantine: 0, infected: 0, total: 10,
  outstanding: { open: 3, overdue: 2, upcoming: 4, next_opens_on: "2026-12-14" },
};

describe("OutstandingChips", () => {
  it("shows short chips with written-out tooltip and filters on click and keyboard", () => {
    const onSelect = vi.fn();
    const parentClick = vi.fn();
    render(<div onClick={parentClick}><OutstandingChips summary={summary} onSelect={onSelect} /></div>);

    expect(screen.getByRole("group", { name: "Noch nicht eingereicht" })).toBeTruthy();
    expect(screen.getByText("3 offen")).toBeTruthy();
    expect(screen.getByText("2 überfällig")).toBeTruthy();
    expect(screen.getByText("4 öffnen später (ab 14.12.)")).toBeTruthy();

    const overdue = screen.getByRole("button", { name: /2 Elemente sind überfällig/ });
    expect(overdue.getAttribute("title")).toBe("2 Elemente sind überfällig: Zeitfenster abgelaufen, nicht eingereicht");
    fireEvent.click(overdue);
    expect(onSelect).toHaveBeenCalledWith("overdue");
    // Der Klick öffnet nicht zusätzlich die Karte darunter
    expect(parentClick).not.toHaveBeenCalled();

    // Native Knöpfe: per Tab erreichbar, Enter/Leertaste lösen click aus
    const upcoming = screen.getByRole("button", { name: /noch nicht eröffnet/ });
    upcoming.focus();
    expect(document.activeElement).toBe(upcoming);
    expect(upcoming.tagName).toBe("BUTTON");
    expect(upcoming.getAttribute("type")).toBe("button");
  });

  it("renders static text without buttons and nothing when completed or nothing outstanding", () => {
    const { container, rerender } = render(<OutstandingChips summary={summary} />);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    expect(screen.getByText("3 Elemente sind offen und noch nicht eingereicht")).toBeTruthy();
    rerender(<OutstandingChips summary={summary} completed />);
    expect(container.textContent).toBe("");
    rerender(<OutstandingChips summary={{ ...summary, outstanding: { open: 0, overdue: 0, upcoming: 0, next_opens_on: null } }} />);
    expect(container.textContent).toBe("");
  });

  it("uses singular forms", () => {
    render(<OutstandingChips summary={{ ...summary, outstanding: { open: 0, overdue: 0, upcoming: 1, next_opens_on: null } }} />);
    expect(screen.getByText("1 öffnet später")).toBeTruthy();
  });
});
