// Vorschlag für die Login-Adresse aus der Mitgliederdatenbank (1.12): nie automatisch, Übernehmen /
// Ignorieren als echte Knöpfe; nach «Ignorieren» bleibt die dezente Aktion «E-Mail aus … übernehmen».
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { HitobitoEmailSuggestion } from "./hitobito-email-suggestion";

const PERSON = { external_source: "jubla", external_email_suggestion: "pia.neu@example.org", external_email_suggestion_hidden: false };

describe("HitobitoEmailSuggestion", () => {
  it("zeigt den Vorschlag mit Quelle und löst Übernehmen bzw. Ignorieren aus (Tastatur)", () => {
    const onAccept = vi.fn();
    const onIgnore = vi.fn();
    render(<HitobitoEmailSuggestion person={PERSON} source="jubla.db" onAccept={onAccept} onIgnore={onIgnore} />);
    expect(screen.getByText("jubla.db schlägt pia.neu@example.org als neue Login-Adresse vor.")).toBeInTheDocument();
    const buttons = Array.from(document.querySelectorAll<HTMLElement>("button:not([disabled])"));
    expect(buttons.map((button) => button.textContent)).toEqual(["Übernehmen", "Ignorieren"]);
    buttons[0].focus();
    expect(buttons[0]).toHaveFocus();
    fireEvent.click(buttons[0]);
    fireEvent.click(buttons[1]);
    expect(onAccept).toHaveBeenCalledTimes(1);
    expect(onIgnore).toHaveBeenCalledTimes(1);
  });

  it("nach Ignorieren nur noch die dezente Aktion, die weiterhin übernimmt", () => {
    const onAccept = vi.fn();
    render(<HitobitoEmailSuggestion person={{ ...PERSON, external_email_suggestion_hidden: true }} source="jubla.db" onAccept={onAccept} onIgnore={vi.fn()} />);
    expect(screen.queryByText(/schlägt/)).toBeNull();
    const quiet = screen.getByRole("button", { name: "E-Mail pia.neu@example.org aus jubla.db als Login-Adresse übernehmen" });
    expect(quiet).toHaveTextContent("E-Mail aus jubla.db übernehmen");
    fireEvent.click(quiet);
    expect(onAccept).toHaveBeenCalledTimes(1);
  });

  it("ohne Vorschlag nichts", () => {
    const { container } = render(<HitobitoEmailSuggestion person={{ external_source: "jubla" }} source="jubla.db" onAccept={vi.fn()} onIgnore={vi.fn()} />);
    expect(container).toBeEmptyDOMElement();
  });
});
