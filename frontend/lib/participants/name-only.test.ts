import { describe, expect, it } from "vitest";

import { attendanceParticipants } from "@/components/protocol/protocol-editor-shared";
import { nameOnlyParticipants } from "./name-only";

describe("nameOnlyParticipants (1.12.2, A-1/A-5)", () => {
  it("macht aus der Namensliste Personen ohne Kontaktdaten", () => {
    const people = nameOnlyParticipants([
      { id: "a", display_name: "Anna Muster", first_name: "Anna", last_name: "Muster" },
      { id: "b", display_name: "Ben", first_name: null, last_name: null, exclude_from_attendance: true },
    ]);
    expect(people.map((person) => person.display_name)).toEqual(["Anna Muster", "Ben"]);
    expect(people.every((person) => person.email === null && !person.login_enabled)).toBe(true);
  });

  it("zählt für die Anwesenheit wie die Vorlagenliste (ohne Ausgeschlossene)", () => {
    const roster = nameOnlyParticipants([
      { id: "a", display_name: "Anna", first_name: null, last_name: null },
      { id: "b", display_name: "Ben", first_name: null, last_name: null, exclude_from_attendance: true },
    ]);
    // Keine Mitgliedschaftsdaten: am Sitzungsdatum filtert schon der Server
    expect(attendanceParticipants(roster, "2026-01-10").map((person) => person.id)).toEqual(["a"]);
  });

  it("verträgt eine fehlende Antwort", () => {
    expect(nameOnlyParticipants(null)).toEqual([]);
  });
});
