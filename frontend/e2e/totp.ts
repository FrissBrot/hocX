import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";

// Minimal RFC 6238 TOTP code generator, mirroring backend/app/core/totp.py exactly
// (SHA1, 6 digits, 30s step, base32 secret) so e2e tests can complete TOTP enrollment
// for accounts that require MFA - see mfa_service.py's user_requires_mfa(): any user
// with an admin role in any tenant.

const BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

function decodeBase32(secret: string): Buffer {
  const cleaned = secret.toUpperCase().replace(/=+$/, "");
  let bits = "";
  for (const char of cleaned) {
    const value = BASE32_ALPHABET.indexOf(char);
    if (value === -1) throw new Error(`Invalid base32 character in TOTP secret: ${char}`);
    bits += value.toString(2).padStart(5, "0");
  }
  const bytes: number[] = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) {
    bytes.push(parseInt(bits.slice(i, i + 8), 2));
  }
  return Buffer.from(bytes);
}

export function totpCounter(now: number = Date.now()): number {
  return Math.floor(now / 1000 / 30);
}

export function currentTotpCode(secret: string, now: number = Date.now()): string {
  const counterBuffer = Buffer.alloc(8);
  counterBuffer.writeBigUInt64BE(BigInt(totpCounter(now)));
  const digest = crypto.createHmac("sha1", decodeBase32(secret)).update(counterBuffer).digest();
  const offset = digest[digest.length - 1] & 0x0f;
  const codeInt =
    (((digest[offset] & 0x7f) << 24) |
      ((digest[offset + 1] & 0xff) << 16) |
      ((digest[offset + 2] & 0xff) << 8) |
      (digest[offset + 3] & 0xff)) >>>
    0;
  return String(codeInt % 1_000_000).padStart(6, "0");
}

// mfa_service.py rejects a verification code from the same (or an earlier) 30s counter
// as the one already consumed for this factor (anti-replay: UserMfaFactor.totp_last_counter),
// so a login that immediately follows this account's own TOTP enrolment needs a code from
// a *later* window - waits out whatever's left of the current one, plus a small buffer for
// clock/request skew, rather than producing a code doomed to be rejected.
export async function waitForNextTotpWindow(afterCounter: number, stepSeconds = 30): Promise<void> {
  while (totpCounter(Date.now()) <= afterCounter) {
    const msIntoStep = Date.now() % (stepSeconds * 1000);
    const msRemaining = stepSeconds * 1000 - msIntoStep + 250;
    await new Promise((resolve) => setTimeout(resolve, msRemaining));
  }
}

// Zuletzt verbrauchtes 30-s-Fenster je TOTP-Secret, über Worker-Prozesse hinweg (Datei in
// e2e/.auth, gitignored). Das Backend lehnt einen Code aus einem bereits verbrauchten Fenster ab
// und zählt das als Fehlversuch (guard.consume_factor_attempt, 10 je 15 min und Konto, danach
// mfa_locked). Wer hier zuerst wartet, statt «auf Verdacht» einen sicher abgelehnten Code zu
// schicken, verbraucht keine Fehlversuche.
const USED_COUNTER_FILE = "e2e/.auth/totp-used-counters.json";

function secretKey(secret: string): string {
  return crypto.createHash("sha256").update(secret).digest("hex").slice(0, 16);
}

async function readUsedCounters(): Promise<Record<string, number>> {
  try {
    return JSON.parse(await fs.readFile(USED_COUNTER_FILE, "utf-8")) as Record<string, number>;
  } catch {
    return {};
  }
}

// Merkt ein Fenster als verbraucht - nach JEDEM Versuch mit einem Code dieses Fensters, auch nach
// einem abgelehnten (dann hat es jemand anders verbraucht).
export async function markTotpCounterUsed(secret: string, counter: number): Promise<void> {
  const used = await readUsedCounters();
  const key = secretKey(secret);
  if ((used[key] ?? -1) >= counter) return;
  used[key] = counter;
  await fs.mkdir(path.dirname(USED_COUNTER_FILE), { recursive: true });
  await fs.writeFile(USED_COUNTER_FILE, JSON.stringify(used));
}

// Code aus einem Fenster, das noch niemand verbraucht hat (wartet höchstens bis zum nächsten).
export async function freshTotpCode(secret: string): Promise<{ code: string; counter: number }> {
  const last = (await readUsedCounters())[secretKey(secret)];
  if (last !== undefined) await waitForNextTotpWindow(last);
  const now = Date.now();
  return { code: currentTotpCode(secret, now), counter: totpCounter(now) };
}

// TOTP-Secrets von Konten, die ein Spec-Fixture im selben Prozess angelegt hat (isolated-tenant.ts):
// step-up.ts bestätigt damit, ohne e2e/.auth/tenant-totp.json (nur die Konten aus auth.setup.ts) zu
// ändern. Je Worker-Prozess, nicht geteilt.
const registeredSecrets = new Map<string, string>();
export function registerTotpSecret(email: string, secret: string): void {
  registeredSecrets.set(email, secret);
}
export function registeredTotpSecret(email: string): string | undefined {
  return registeredSecrets.get(email);
}
