import { afterEach, describe, expect, it, vi } from "vitest";

import { locales } from "@/i18n/locale-config.generated";

import { SECURITY_CLAIMS } from "./security-claims";
import { securityTxt } from "./security-txt";

afterEach(() => vi.unstubAllEnvs());

describe("securityTxt (RFC 9116)", () => {
  it("nennt den GitHub-Meldeweg, Richtlinie, Sprachen und ein Ablaufdatum nach der letzten Prüfung", () => {
    const text = securityTxt("app.example.ch", "2026-12-05");
    expect(text).toContain(`Contact: ${SECURITY_CLAIMS.report_url}\n`);
    expect(text).toContain("Expires: 2027-10-31T00:00:00Z\n");
    expect(text).toContain(`Policy: ${SECURITY_CLAIMS.repository_url}/blob/main/SECURITY.md\n`);
    expect(text).toContain(`Preferred-Languages: ${locales.join(", ")}\n`);
    expect(text).not.toContain("Canonical");
  });

  it("nennt die kanonische Adresse nur auf der Website-Domain", () => {
    vi.stubEnv("TRAEFIK_WEBSITE_DOMAIN", "www.example.ch");
    expect(securityTxt("www.example.ch:443")).toContain("Canonical: https://www.example.ch/.well-known/security.txt\n");
    expect(securityTxt("www.example.ch")).toContain("https://www.example.ch/security");
    expect(securityTxt("org.example.ch")).not.toContain("Canonical");
  });

  it("übernimmt keine ungültige Domain aus der Umgebung", () => {
    vi.stubEnv("TRAEFIK_WEBSITE_DOMAIN", "www.example.ch\nContact: mailto:x@evil.test");
    expect(securityTxt("www.example.ch")).not.toContain("evil");
  });
});
