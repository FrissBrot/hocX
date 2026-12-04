import { afterEach, describe, expect, it } from "vitest";

import {
  CLIENT_IP_HEADER,
  CLIENT_IP_SIGNATURE_HEADER,
  backendRequestPath,
  clientIpHeaders,
  clientIpSigningSecret,
  forwardedChain,
  resetClientIpSigningSecretCache,
  signClientIp
} from "./client-ip-signature";

// Offensichtlicher Dummy (kein Secret; gitleaks): 40 × «x», gemeinsamer Testvektor mit dem Backend
const SECRET = "x".repeat(40);
const BASE = "http://backend:8000";

function incoming(values: Record<string, string>): Pick<Headers, "get"> {
  return new Headers(values);
}

afterEach(() => resetClientIpSigningSecretCache());

describe("signClientIp", () => {
  it("stimmt mit dem Backend überein (gemeinsamer Testvektor, backend/tests/test_client_ip_signature.py)", () => {
    expect(signClientIp(SECRET, 1765000000, "get", "/api/auth/session", "203.0.113.7,10.0.0.2")).toBe(
      "v1:1765000000:a6964eef657b7a5314954edaf3c6102a4c46011823f4e5af402bcffb3f9638e2"
    );
  });

  it("bindet Methode, Pfad und Kette", () => {
    const base = signClientIp(SECRET, 1765000000, "GET", "/api/a", "203.0.113.7");
    expect(signClientIp(SECRET, 1765000000, "POST", "/api/a", "203.0.113.7")).not.toBe(base);
    expect(signClientIp(SECRET, 1765000000, "GET", "/api/b", "203.0.113.7")).not.toBe(base);
    expect(signClientIp(SECRET, 1765000000, "GET", "/api/a", "203.0.113.8")).not.toBe(base);
    expect(signClientIp(`${SECRET}x`, 1765000000, "GET", "/api/a", "203.0.113.7")).not.toBe(base);
  });
});

describe("forwardedChain", () => {
  it("übernimmt gültige Adressen ohne Leerzeichen", () => {
    expect(forwardedChain(incoming({ "x-forwarded-for": " 203.0.113.7 , 2001:db8::1" }))).toBe("203.0.113.7,2001:db8::1");
  });

  it("verwirft fehlende, ungültige und zu lange Ketten", () => {
    expect(forwardedChain(incoming({}))).toBeNull();
    expect(forwardedChain(incoming({ "x-forwarded-for": "203.0.113.7, evil header" }))).toBeNull();
    expect(forwardedChain(incoming({ "x-forwarded-for": "unknown" }))).toBeNull();
    expect(forwardedChain(incoming({ "x-forwarded-for": Array(17).fill("10.0.0.1").join(",") }))).toBeNull();
  });
});

describe("clientIpHeaders", () => {
  it("setzt Kette und Signatur über den Pfad ohne Query", () => {
    const headers = clientIpHeaders(incoming({ "x-forwarded-for": "203.0.113.7" }), "GET", "/api/events?skip=0&limit=500", BASE, {
      secret: SECRET,
      now: 1765000000_123
    });
    expect(headers[CLIENT_IP_HEADER]).toBe("203.0.113.7");
    expect(headers[CLIENT_IP_SIGNATURE_HEADER]).toBe(signClientIp(SECRET, 1765000000, "GET", "/api/events", "203.0.113.7"));
  });

  it("ohne Secret oder ohne Kette keine Header", () => {
    expect(clientIpHeaders(incoming({ "x-forwarded-for": "203.0.113.7" }), "GET", "/api/x", BASE, { secret: null })).toEqual({});
    expect(clientIpHeaders(incoming({}), "GET", "/api/x", BASE, { secret: SECRET })).toEqual({});
  });

  it("Pfad wie ihn das Backend sieht (prozentkodiert)", () => {
    expect(backendRequestPath("/api/files/a b?x=1", BASE)).toBe("/api/files/a%20b");
  });
});

describe("clientIpSigningSecret", () => {
  it("verlangt mindestens 32 Zeichen", () => {
    expect(clientIpSigningSecret({ CLIENT_IP_SIGNING_SECRET: "kurz" } as NodeJS.ProcessEnv)).toBeNull();
    expect(clientIpSigningSecret({ CLIENT_IP_SIGNING_SECRET: SECRET } as NodeJS.ProcessEnv)).toBe(SECRET);
    expect(clientIpSigningSecret({} as NodeJS.ProcessEnv)).toBeNull();
  });

  it("liest die Secret-Datei, fehlt sie: aus", () => {
    expect(clientIpSigningSecret({ CLIENT_IP_SIGNING_SECRET_FILE: "/nonexistent/secret" } as NodeJS.ProcessEnv)).toBeNull();
  });
});
