import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AssignmentVisibilityWarning } from "./assignment-visibility-warning";

const people = [
  { id: "a", name: "Anna" },
  { id: "b", name: "Ben" },
  { id: "c", name: "Cleo" },
];

describe("Warnung beim Zuweisen (Nutzerentscheid 1.12.2)", () => {
  it("nennt nur Personen, die das Zugewiesene nicht sehen, und bittet ohne Rollenverwaltung um Weitergabe", () => {
    render(
      <AssignmentVisibilityWarning
        people={people}
        kind="todo"
        visibility={{
          a: { participant_id: "a", can_see: true, visible_after_close: false, missing_permission: null },
          b: { participant_id: "b", can_see: false, visible_after_close: true, missing_permission: null },
          c: { participant_id: "c", can_see: false, visible_after_close: false, missing_permission: null },
        }}
      />
    );
    expect(screen.queryByText(/Anna/)).toBeNull();
    expect(screen.getByText("Ben sieht diese Pendenz erst, wenn das Protokoll abgeschlossen ist.")).toBeTruthy();
    expect(screen.getByText("Cleo kann diese Pendenz mit ihren Rechten nicht sehen.")).toBeTruthy();
    expect(screen.getAllByText(/Bitte eine Person mit Rollenverwaltung informieren/)).toHaveLength(2);
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("zeigt mit Rollenverwaltung das fehlende Recht und Links zu Rollen und Person", () => {
    render(
      <AssignmentVisibilityWarning
        people={[{ id: "c", name: "Cleo" }]}
        kind="submission"
        visibility={{ c: { participant_id: "c", can_see: false, visible_after_close: false, missing_permission: "submissions.read" } }}
      />
    );
    expect(screen.getByText("Cleo kann diese Abgabe mit ihren Rechten nicht sehen.")).toBeTruthy();
    expect(screen.getByText(/«Abgaben ansehen»/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Rollen öffnen" }).getAttribute("href")).toBe("/users/roles");
    expect(screen.getByRole("link", { name: "Cleo öffnen" }).getAttribute("href")).toBe("/participants/c");
  });

  it("zeigt nichts, solange alle sehen können oder nichts geladen ist", () => {
    const { container } = render(<AssignmentVisibilityWarning people={people} kind="todo" visibility={{}} />);
    expect(container.innerHTML).toBe("");
  });
});
