import { describe, expect, it } from "vitest";

import { repositoryHref, sourceRef, type SecurityClaims } from "./security-claims";

const base = { repository_url: "https://github.com/x/y" } as SecurityClaims;
const built = { ...base, source_ref: "0123abc" } as SecurityClaims;

describe("Belege der Sicherheitsseite (Plan 1.14 D)", () => {
  it("verlinkt in Produktion das Release-Tag mit Zeile", () => {
    for (const version of ["1.14.0", "v1.14.0"]) {
      const source = sourceRef(built, version);
      expect(source).toEqual({ ref: "v1.14.0", exact: true });
      expect(repositoryHref(built, "backend/app/a.py", { line: 12, source })).toBe("https://github.com/x/y/blob/v1.14.0/backend/app/a.py#L12");
    }
  });

  it("verlinkt Testkandidaten auf den Build-Commit", () => {
    const source = sourceRef(built, "test-20261210-0123abc-r7");
    expect(repositoryHref(built, "backend/app/a.py", { line: 3, source })).toBe("https://github.com/x/y/blob/0123abc/backend/app/a.py#L3");
  });

  it("fällt ohne Build-Stand auf die Datei im Hauptzweig zurück (ohne Zeile)", () => {
    const source = sourceRef(base, "1.14.0");
    expect(source.exact).toBe(false);
    expect(repositoryHref(base, "backend/app/a.py", { line: 3, source })).toBe("https://github.com/x/y/blob/main/backend/app/a.py");
    expect(repositoryHref(base, "RUNBOOK.md", { anchor: "15-backup", source })).toBe("https://github.com/x/y/blob/main/RUNBOOK.md#15-backup");
    expect(repositoryHref(base, "backend", { dir: true, source })).toBe("https://github.com/x/y/tree/main/backend");
  });
});
