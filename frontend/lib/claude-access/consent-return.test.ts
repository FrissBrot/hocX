import { beforeEach, describe, expect, it } from "vitest";

import { consentRequestFromHash, rememberConsentReturn, takeConsentReturn } from "@/lib/claude-access/consent-return";

describe("consent return after login", () => {
  beforeEach(() => window.sessionStorage.clear());

  it("reads only well-formed request IDs from the fragment", () => {
    expect(consentRequestFromHash("#request=abcDEF12_-")).toBe("abcDEF12_-");
    expect(consentRequestFromHash("#request=../../evil")).toBeNull();
    expect(consentRequestFromHash("")).toBeNull();
  });

  it("returns the consent route once and only while fresh", () => {
    rememberConsentReturn("abcdefgh1234", 1_000);
    expect(takeConsentReturn(2_000)).toBe("/claude-connect#request=abcdefgh1234");
    expect(takeConsentReturn(2_000)).toBeNull();
    rememberConsentReturn("abcdefgh1234", 1_000);
    expect(takeConsentReturn(1_000 + 11 * 60 * 1000)).toBeNull();
  });

  it("never builds a target from tampered storage", () => {
    window.sessionStorage.setItem("hocx.claudeConsentReturn", JSON.stringify({ id: "https://evil.example", at: Date.now() }));
    expect(takeConsentReturn()).toBeNull();
  });
});
