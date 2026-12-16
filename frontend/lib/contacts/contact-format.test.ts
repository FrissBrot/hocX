import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api/client";
import { EMPTY_CONTACT, addressLines, contactErrorField, formatContactValue, formatPhone, hasContactDetails, isContactMfaError } from "./contact-format";

describe("Kontaktdaten: Anzeige (1.17)", () => {
  it("gruppiert Telefonnummern aus E.164", () => {
    expect(formatPhone("+41791234567")).toBe("+41 79 123 45 67");
    expect(formatPhone("+4232345678")).toBe("+423 234 56 78");
    expect(formatPhone("+49301234567")).toBe("+49 301 234 567");
    expect(formatPhone("+12025550123")).toBe("+1 202 555 012 3");
    expect(formatPhone("079 123")).toBe("079 123");
    expect(formatPhone(null)).toBe("");
  });

  it("zeigt die Adresse als Zeilen, das Land nur ausserhalb der Schweiz", () => {
    const contact = { ...EMPTY_CONTACT, address_extra: "c/o Muster", street: "Bahnhofstrasse 1", zip: "8001", town: "Zürich", country: "CH" };
    expect(addressLines(contact, "de")).toEqual(["c/o Muster", "Bahnhofstrasse 1", "8001 Zürich"]);
    expect(addressLines({ ...contact, address_extra: null, country: "DE", zip: "10115", town: "Berlin" }, "de")).toEqual(["Bahnhofstrasse 1", "10115 Berlin", "Deutschland"]);
  });

  it("formatiert Verlaufswerte je Feld", () => {
    expect(formatContactValue("birthdate", "1990-04-05", "de")).toBe("05.04.1990");
    expect(formatContactValue("phone_mobile", "+41791234567", "de")).toBe("+41 79 123 45 67");
    expect(formatContactValue("country", "FR", "fr")).toBe("France");
    expect(formatContactValue("street", null, "de")).toBe("");
  });

  it("zählt den Übernamen nicht als Kontaktdaten", () => {
    expect(hasContactDetails({ ...EMPTY_CONTACT, nickname: "Flamme" })).toBe(false);
    expect(hasContactDetails({ ...EMPTY_CONTACT, phone_other: "+41441234567" })).toBe(true);
  });

  it("erkennt den MFA-Fehler und das Feld eines Prüffehlers", () => {
    expect(isContactMfaError(new ApiError("x", "auth", 403, { code: "contact_details_mfa_required" }))).toBe(true);
    expect(isContactMfaError(new ApiError("x", "auth", 403, { code: "forbidden" }))).toBe(false);
    expect(contactErrorField(new ApiError("x", "validation", 400, { code: "contact_phone_invalid", params: { field: "phone_mobile" } }))).toBe("phone_mobile");
    expect(contactErrorField(new ApiError("x", "validation", 400, { code: "contact_phone_invalid", params: { field: "phone" } }))).toBeNull();
  });
});
