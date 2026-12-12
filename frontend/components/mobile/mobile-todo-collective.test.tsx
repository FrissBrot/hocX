import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { TodoCollectiveMember } from "@/types/api";

import { MobileCollectiveMembers, MobileCollectiveToggle } from "./mobile-todo-collective";

const member = (index: number, extra: Partial<TodoCollectiveMember> = {}): TodoCollectiveMember => ({
  todo_id: `child-${index}`, participant_id: `p-${index}`, name: `Person ${index}`, todo_status_code: "open", completed_at: null, due: null, ...extra,
});

afterEach(cleanup);

describe("mobile Sammelpendenz (1.15, Design s7)", () => {
  it("shows five people first, then all of them with «Alle N Personen»", () => {
    const members = Array.from({ length: 9 }, (_, index) => member(index + 1));
    render(<MobileCollectiveMembers members={members} runningFines={new Set()} onOpenMember={() => undefined} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(6);
    fireEvent.click(screen.getByRole("button", { name: "Alle 9 Personen" }));
    expect(screen.getByText("Person 9")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Weniger zeigen" })).toHaveAttribute("aria-expanded", "true");
  });

  it("lists open people before done ones and marks a running fine", () => {
    const members = [member(1, { todo_status_code: "done" }), member(2, { due: "2000-01-01" })];
    render(<MobileCollectiveMembers members={members} runningFines={new Set(["child-2"])} onOpenMember={() => undefined} />);
    const names = screen.getAllByText(/^Person \d$/).map((node) => node.textContent);
    expect(names).toEqual(["Person 2", "Person 1"]);
    expect(screen.getByText("Busse läuft")).toBeInTheDocument();
    expect(screen.getByText("Erledigt")).toBeInTheDocument();
  });

  it("opens the person's own todo when it is loaded", () => {
    const open = vi.fn();
    render(<MobileCollectiveMembers members={[member(1), member(2)]} runningFines={new Set()} onOpenMember={(id) => (id === "child-1" ? () => open(id) : undefined)} />);
    fireEvent.click(screen.getByRole("button", { name: /Person 1/ }));
    expect(open).toHaveBeenCalledWith("child-1");
    expect(screen.queryByRole("button", { name: /Person 2/ })).toBeNull();
  });

  it("the arrow toggles with the keyboard-reachable button and announces the state", () => {
    const toggle = vi.fn();
    render(<MobileCollectiveToggle expanded={false} task="Umfrage" onToggle={toggle} />);
    const button = screen.getByRole("button", { name: "Personen von «Umfrage» zeigen" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(button);
    expect(toggle).toHaveBeenCalledOnce();
  });
});
