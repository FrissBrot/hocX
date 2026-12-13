import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AssignmentLaterMark, AssignmentVisibilityBlockNote, AssignmentVisibilityWarning } from "./assignment-visibility-warning";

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
          b: { participant_id: "b", can_see: false, visible_after_close: true, missing_permission: null, reason: "draft_later" },
          c: { participant_id: "c", can_see: false, visible_after_close: false, missing_permission: null },
        }}
      />
    );
    expect(screen.queryByText(/Anna/)).toBeNull();
    expect(screen.getByText("Ben sieht diese Pendenz, sobald das Protokoll abgeschlossen ist.")).toBeTruthy();
    expect(screen.getByText("Cleo kann diese Pendenz mit den aktuellen Rechten nicht sehen.")).toBeTruthy();
    expect(screen.getAllByText(/Bitte eine Person mit Rollenverwaltung informieren/)).toHaveLength(1);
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
    expect(screen.getByText("Cleo kann diese Abgabe mit den aktuellen Rechten nicht sehen.")).toBeTruthy();
    expect(screen.getByText(/«Abgaben ansehen»/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Rollen öffnen" }).getAttribute("href")).toBe("/users/roles");
    expect(screen.getByRole("link", { name: "Cleo öffnen" }).getAttribute("href")).toBe("/participants/c");
  });

  it("zeigt nichts, solange alle sehen können oder nichts geladen ist", () => {
    const { container } = render(<AssignmentVisibilityWarning people={people} kind="todo" visibility={{}} />);
    expect(container.innerHTML).toBe("");
  });

  it("zeigt im Entwurf nur eine stille Zeile ohne Warnung und Links", () => {
    render(
      <AssignmentVisibilityWarning
        people={[{ id: "b", name: "Ben" }]}
        kind="todo"
        visibility={{ b: { participant_id: "b", can_see: false, visible_after_close: true, missing_permission: null, reason: "draft_later" } }}
      />
    );
    expect(screen.getByTestId("assignment-visibility-note").textContent).toBe("Ben sieht diese Pendenz, sobald das Protokoll abgeschlossen ist.");
    expect(screen.queryByTestId("assignment-visibility-warning")).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("nennt den richtigen Grund mit passendem Link", () => {
    const base = { participant_id: "c", can_see: false, visible_after_close: false, missing_permission: null };
    const { rerender } = render(
      <AssignmentVisibilityWarning people={[{ id: "c", name: "Cleo" }]} kind="todo" visibility={{ c: { ...base, reason: "not_in_circle", circle_name: "Vorstand" } }} />
    );
    expect(screen.getByText("Cleo kann diese Pendenz nicht sehen: nicht im Lesekreis «Vorstand».")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Lesekreis öffnen" }).getAttribute("href")).toBe("/users/reading-circles");
    rerender(<AssignmentVisibilityWarning people={[{ id: "c", name: "Cleo" }]} kind="todo" visibility={{ c: { ...base, reason: "missing_read", missing_permission: "meetings.read" } }} />);
    expect(screen.getByText("Cleo kann diese Pendenz nicht sehen: fehlendes Recht «Sitzungen ansehen».")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Rollen öffnen" })).toBeTruthy();
    rerender(<AssignmentVisibilityWarning people={[{ id: "c", name: "Cleo" }]} kind="todo" visibility={{ c: { ...base, reason: "level" } }} />);
    expect(screen.getByText("Cleo kann diese Pendenz nicht sehen: Stufe des Protokolls über der Höchststufe der Rolle.")).toBeTruthy();
  });

  it("bündelt den Entwurfs-Hinweis einmal je Block mit Anzahl und markiert die Person mit Uhr-Symbol", () => {
    const later = { can_see: false, visible_after_close: true, missing_permission: null, reason: "draft_later" as const };
    const { container, rerender } = render(
      <AssignmentVisibilityBlockNote people={[{ id: "b", name: "Ben", count: 2 }]} visibility={{ b: { participant_id: "b", ...later } }} />
    );
    const note = screen.getByTestId("assignment-visibility-block-note");
    expect(note.getAttribute("role")).toBe("note");
    expect(note.textContent).toBe("Ben sieht 2 Pendenzen, sobald das Protokoll abgeschlossen ist.");
    expect(container.querySelector("a")).toBeNull();
    rerender(<AssignmentVisibilityBlockNote people={[{ id: "b", name: "Ben", count: 1 }, { id: "a", name: "Anna", count: 1 }]} visibility={{ b: { participant_id: "b", ...later }, a: { participant_id: "a", ...later } }} />);
    expect(screen.getByTestId("assignment-visibility-block-note").textContent).toBe("Ben, Anna sehen ihre Pendenzen, sobald das Protokoll abgeschlossen ist.");
    rerender(<AssignmentVisibilityBlockNote people={[{ id: "b", name: "Ben", count: 1 }]} visibility={{}} />);
    expect(container.innerHTML).toBe("");
    rerender(<AssignmentLaterMark />);
    expect(screen.getByRole("img", { name: "Sichtbar, sobald das Protokoll abgeschlossen ist" })).toBeTruthy();
    // Design «Pendenzen im Protokoll»: mit Namen sagt der Tooltip auch, wo die Pendenz dann steht
    rerender(<AssignmentLaterMark name="Lea Huber" />);
    expect(screen.getByRole("img", { name: "Lea Huber sieht diese Pendenz, sobald das Protokoll abgeschlossen ist. Dann steht sie auch unter «Meine Aufgaben»." })).toBeTruthy();
  });

  it("zeigt mit hideLater im Block keine Zeile je Pendenz", () => {
    const { container } = render(
      <AssignmentVisibilityWarning
        hideLater
        people={[{ id: "b", name: "Ben" }]}
        kind="todo"
        visibility={{ b: { participant_id: "b", can_see: false, visible_after_close: true, missing_permission: null, reason: "draft_later" } }}
      />
    );
    expect(container.innerHTML).toBe("");
  });
});
