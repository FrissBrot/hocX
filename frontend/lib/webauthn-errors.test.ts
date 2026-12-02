import { expect, it } from "vitest";

import { isPasskeyCancellation, PasskeyCancelledError } from "@/lib/webauthn-errors";

it("erkennt Abbruch und Ablehnung ohne Nutzergeste, aber keine echten Fehler", () => {
  expect(isPasskeyCancellation(new DOMException("x", "NotAllowedError"))).toBe(true);
  expect(isPasskeyCancellation(new DOMException("x", "AbortError"))).toBe(true);
  expect(isPasskeyCancellation(new PasskeyCancelledError("x"))).toBe(true);
  expect(isPasskeyCancellation(new DOMException("x", "SecurityError"))).toBe(false);
  expect(isPasskeyCancellation(new DOMException("x", "InvalidStateError"))).toBe(false);
  expect(isPasskeyCancellation(new Error("Netzwerk"))).toBe(false);
  expect(isPasskeyCancellation(null)).toBe(false);
  expect(isPasskeyCancellation("NotAllowedError")).toBe(false);
});
