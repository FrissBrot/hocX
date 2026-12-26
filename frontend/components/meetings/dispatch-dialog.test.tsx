import { describe, expect, it } from "vitest";

import { dispatchPayload, sendableRecipients } from "./dispatch-dialog";

describe("Versand-Dialog (1.19 D3)", () => {
  const recipients = [
    { id: "a", name: "Anna", reason: null },
    { id: "b", name: "Ben", reason: "mail_off" },
    { id: "c", name: "Cleo", reason: "no_email" },
  ];

  it("zählt nur Sendbare ohne Abgewählte (nur in hocX zählt mit)", () => {
    expect(sendableRecipients(recipients, new Set()).map((r) => r.id)).toEqual(["a", "b"]);
    expect(sendableRecipients(recipients, new Set(["a"])).map((r) => r.id)).toEqual(["b"]);
  });

  it("schickt nur Abwahlen und die Optionen der Art, nie Adressen", () => {
    const state = { subject: " Höck ", body: "Text", agenda: true, ics: false, pdf: true, excluded: new Set(["c"]) };
    expect(dispatchPayload("invitation", state)).toEqual({ subject: "Höck", body: "Text", options: { agenda: true, ics: false, rsvp: false }, excluded: ["c"], test: false });
    expect(dispatchPayload("protocol", state, true).options).toEqual({ pdf: true });
  });
});
