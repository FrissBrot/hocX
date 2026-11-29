import { describe, expect, it } from "vitest";

import { campExportLinks, parseCampId } from "./ecamp";

const HOST = "app.ecamp3.ch";

describe("parseCampId", () => {
  it.each([
    ["https://app.ecamp3.ch/camps/a1b2c3d4e5f6/SoLa26/dashboard", "a1b2c3d4e5f6"],
    ["https://app.ecamp3.ch/camps/a1b2c3d4e5f6", "a1b2c3d4e5f6"],
    ["  https://APP.ecamp3.ch/camps/a1b2c3d4e5f6/x?y=1  ", "a1b2c3d4e5f6"],
    ["https://app.ecamp3.ch:443/camps/a1b2c3d4e5f6/x", "a1b2c3d4e5f6"],
    ["a1b2c3d4e5f6", "a1b2c3d4e5f6"],
  ])("liest die Lager-ID aus %s", (input, expected) => {
    expect(parseCampId(input, HOST)).toBe(expected);
  });

  it.each([
    "",
    "keine adresse",
    "http://app.ecamp3.ch/camps/a1b2c3d4e5f6/x",
    "https://app.ecamp3.ch/camps/A1B2C3D4E5F6/x",
    "https://app.ecamp3.ch/camps/a1b2c3d4e5/x",
    "https://app.ecamp3.ch/camps/a1b2c3d4e5f6a/x",
    "https://app.ecamp3.ch/api/camps/a1b2c3d4e5f6",
    "https://app.ecamp3.ch:8443/camps/a1b2c3d4e5f6",
    "https://user:pw@app.ecamp3.ch/camps/a1b2c3d4e5f6",
    "javascript:alert(1)",
  ])("lehnt ungültige Eingaben ab: %s", (input) => {
    expect(parseCampId(input, HOST)).toBeNull();
  });

  it.each([
    "https://evil.example/camps/a1b2c3d4e5f6/x",
    "https://app.ecamp3.ch.evil.example/camps/a1b2c3d4e5f6",
    "https://ecamp3.ch/camps/a1b2c3d4e5f6",
  ])("lehnt fremde Hosts ab: %s", (input) => {
    expect(parseCampId(input, HOST)).toBeNull();
  });

  it("baut ohne konfigurierten Host keine Adresse aus einer URL", () => {
    expect(parseCampId("https://app.ecamp3.ch/camps/a1b2c3d4e5f6", "")).toBeNull();
  });
});

describe("campExportLinks", () => {
  it("zeigt nur auf den konfigurierten Host", () => {
    expect(campExportLinks(HOST, "a1b2c3d4e5f6")).toEqual({
      activities: "https://app.ecamp3.ch/api/camps/a1b2c3d4e5f6/activities.jsonhal",
      camp: "https://app.ecamp3.ch/api/camps/a1b2c3d4e5f6.jsonhal",
    });
  });
});
