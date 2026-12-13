import { describe, expect, it } from "vitest";

import { isProtectedTarget, protectedDownloadHref, protectedTargetFor, splitTarget } from "./protected-download";

describe("protected-download (K8)", () => {
  it("lässt nur eigene POST-Wege unter /api zu", () => {
    expect(isProtectedTarget("/api/stored-files/0190-abc/protected-download?part=image")).toBe(true);
    expect(isProtectedTarget("/api/documents/a/versions/b/files/pdf/protected-download")).toBe(true);
    expect(isProtectedTarget("https://evil.example/api/x/protected-download")).toBe(false);
    expect(isProtectedTarget("/api/../auth/protected-download")).toBe(false);
    expect(isProtectedTarget("/api/stored-files/a/content")).toBe(false);
    expect(isProtectedTarget(null)).toBe(false);
  });

  it("legt Query-Teile in den Body", () => {
    expect(splitTarget("/api/stored-files/a/protected-download?part=both")).toEqual({
      path: "/api/stored-files/a/protected-download",
      extra: { part: "both" },
    });
  });

  it("leitet den POST-Weg aus bekannten Download-Wegen ab", () => {
    expect(protectedTargetFor("/api/documents/a/versions/b/files/pdf?download=true")).toBe("/api/documents/a/versions/b/files/pdf/protected-download");
    expect(protectedTargetFor("/api/stored-files/a/content")).toBe("/api/stored-files/a/protected-download");
    expect(protectedDownloadHref("/api/x/protected-download", "a b.pdf")).toBe("/protected-download?target=%2Fapi%2Fx%2Fprotected-download&name=a+b.pdf");
  });
});
