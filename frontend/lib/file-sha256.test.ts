import { createHash } from "node:crypto";

import { describe, expect, it } from "vitest";

import { Sha256, fileSha256 } from "./file-sha256";

function reference(data: Uint8Array): string {
  return createHash("sha256").update(data).digest("hex");
}

function bytes(length: number, seed = 7): Uint8Array {
  const out = new Uint8Array(length);
  let state = seed;
  for (let i = 0; i < length; i++) {
    state = (state * 1103515245 + 12345) >>> 0;
    out[i] = state >>> 24;
  }
  return out;
}

describe("Sha256 (schrittweise, Register B-09)", () => {
  it("entspricht den FIPS-Testvektoren", () => {
    expect(new Sha256().hex()).toBe("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
    expect(new Sha256().update(new TextEncoder().encode("abc")).hex()).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  });

  it("gleich wie Node-crypto für Längen um die Blockgrenzen, in beliebigen Stücken", () => {
    for (const length of [1, 55, 56, 63, 64, 65, 119, 120, 1000, 70_001]) {
      const data = bytes(length, length);
      const hash = new Sha256();
      for (let offset = 0; offset < length; offset += 37) hash.update(data.subarray(offset, offset + 37));
      expect(hash.hex(), String(length)).toBe(reference(data));
    }
  });

  it("ist nach hex() abgeschlossen", () => {
    const hash = new Sha256();
    hash.hex();
    expect(() => hash.update(new Uint8Array(1))).toThrow();
  });

  it("fileSha256 liefert denselben Wert wie der Server erwartet", async () => {
    const data = bytes(5000);
    expect(await fileSha256(new Blob([data]))).toBe(reference(data));
  });
});
