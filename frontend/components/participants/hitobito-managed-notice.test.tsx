// Datenhoheit hitobito (1.12): Kennzeichnung «Verwaltet über hitobito», Link zur Person in hitobito,
// «Verknüpfung aufheben» nur mit Recht, per Tastatur erreichbar.
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { HitobitoManagedNotice, hitobitoManaged, isHitobitoManaged } from "./hitobito-managed-notice";

const PERSON = {
  external_source: "midata", external_url: "https://db.scout.ch/people/42",
  external_managed_fields: ["first_name", "last_name", "display_name", "email", "joined_at", "left_at"],
};

describe("HitobitoManagedNotice", () => {
  it("kennzeichnet die Instanz und verlinkt die Person in hitobito in einem neuen Tab", () => {
    render(<HitobitoManagedNotice person={PERSON} id="n1" />);
    expect(screen.getByText("Verwaltet über hitobito (MiData)")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /In MiData öffnen/ });
    expect(link).toHaveAttribute("href", "https://db.scout.ch/people/42");
    expect(link).toHaveAttribute("target", "_blank");
    expect(screen.queryByRole("button", { name: "Verknüpfung mit hitobito aufheben" })).toBeNull();
  });

  it("ohne sicheren Link nur der Hinweis, wo man ändert", () => {
    render(<HitobitoManagedNotice person={{ ...PERSON, external_source: "cevi", external_url: null }} id="n2" />);
    expect(screen.getByText("Ändern in cevi.db")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("Aufheben ist ein echter Button im Tab-Fluss (nach dem Link) und löst die Aktion aus", () => {
    const onUnlink = vi.fn();
    render(<HitobitoManagedNotice person={PERSON} id="n3" onUnlink={onUnlink} />);
    const focusable = Array.from(document.querySelectorAll<HTMLElement>("a[href], button:not([disabled])"));
    expect(focusable.map((element) => element.textContent)).toEqual([expect.stringMatching(/In MiData öffnen/), "Verknüpfung mit hitobito aufheben"]);
    const button = screen.getByRole("button", { name: "Verknüpfung mit hitobito aufheben" });
    expect(button).toHaveAttribute("type", "button");
    button.focus();
    expect(button).toHaveFocus();
    fireEvent.click(button);
    expect(onUnlink).toHaveBeenCalledTimes(1);
  });

  it("Hilfsfunktionen erkennen gesperrte Felder", () => {
    expect(hitobitoManaged(PERSON)).toBe(true);
    expect(isHitobitoManaged(PERSON, "email")).toBe(true);
    expect(isHitobitoManaged({ external_managed_fields: [] }, "email")).toBe(false);
    expect(hitobitoManaged(null)).toBe(false);
  });
});
