import crypto from "node:crypto";
import fs from "node:fs/promises";
import { writeFileSync } from "node:fs";

// Software-Passkey für die API-Anmeldung der Plattform-Admins in auth.setup.ts: Admins melden sich
// nur noch mit Passwort + Passkey an (backend admin_mfa_service.py). Im Browser übernimmt das der
// virtuelle CDP-Authenticator (webauthn.ts); für reine API-Kontexte erzeugt diese Klasse echte
// WebAuthn-Antworten (Attestation «none», ECDSA P-256), die das Backend vollständig prüft.
// Gegenstück zu backend/tests/soft_passkey.py.

function b64url(data: Buffer | Uint8Array): string {
  return Buffer.from(data).toString("base64url");
}

function head(major: number, value: number): Buffer {
  if (value < 24) return Buffer.from([(major << 5) | value]);
  if (value < 256) return Buffer.from([(major << 5) | 24, value]);
  const out = Buffer.alloc(3);
  out[0] = (major << 5) | 25;
  out.writeUInt16BE(value, 1);
  return out;
}

type CborValue = number | string | Buffer | Map<CborValue, CborValue>;

function cbor(value: CborValue): Buffer {
  if (typeof value === "number") return value >= 0 ? head(0, value) : head(1, -1 - value);
  if (typeof value === "string") {
    const raw = Buffer.from(value, "utf8");
    return Buffer.concat([head(3, raw.length), raw]);
  }
  if (Buffer.isBuffer(value)) return Buffer.concat([head(2, value.length), value]);
  const parts = [head(5, value.size)];
  for (const [key, entry] of value) parts.push(cbor(key), cbor(entry));
  return Buffer.concat(parts);
}

const FLAGS_UP_UV = 0x01 | 0x04;
const FLAG_AT = 0x40;
// Backup-Flags BE/BS (WebAuthn L3, Backend B-04): synchronisierter Passkey
const FLAGS_BACKUP = 0x08 | 0x10;

// synced: wie ein synchronisierter Passkey (iCloud, Google) - BE/BS gesetzt, Zähler bleibt 0. So
// können parallele Worker denselben Passkey nutzen, ohne dass das Backend einen zurücklaufenden
// Zähler als möglichen Klon sperrt (Mandanten-Admins seit der Passkey-Pflicht 1.15).
type StoredPasskey = { privateKeyPem: string; credentialId: string; signCount: number; synced?: boolean };

export class SoftPasskey {
  private readonly privateKey: crypto.KeyObject;
  readonly credentialId: Buffer;
  private signCount: number;
  readonly synced: boolean;
  // Datei, aus der der Passkey geladen wurde: jede Bestätigung schreibt den Zähler sofort zurück, damit
  // ein Wiederholungslauf (retries) oder der nächste Test nie einen verbrauchten Zähler verwendet -
  // das Backend sperrte den Passkey sonst als möglichen Klon.
  private file: string | null = null;

  private constructor(privateKey: crypto.KeyObject, credentialId: Buffer, signCount: number, synced = false) {
    this.privateKey = privateKey;
    this.credentialId = credentialId;
    this.signCount = signCount;
    this.synced = synced;
  }

  static create(options: { synced?: boolean } = {}): SoftPasskey {
    const { privateKey } = crypto.generateKeyPairSync("ec", { namedCurve: "P-256" });
    return new SoftPasskey(privateKey, crypto.randomBytes(16), 0, options.synced ?? false);
  }

  private flags(): number {
    return FLAGS_UP_UV | (this.synced ? FLAGS_BACKUP : 0);
  }

  static async load(file: string): Promise<SoftPasskey | null> {
    try {
      const stored = JSON.parse(await fs.readFile(file, "utf8")) as StoredPasskey;
      const passkey = new SoftPasskey(
        crypto.createPrivateKey(stored.privateKeyPem), Buffer.from(stored.credentialId, "base64url"), stored.signCount, stored.synced ?? false,
      );
      passkey.file = file;
      return passkey;
    } catch {
      return null;
    }
  }

  private serialize(): string {
    const stored: StoredPasskey = {
      privateKeyPem: this.privateKey.export({ type: "pkcs8", format: "pem" }).toString(),
      credentialId: b64url(this.credentialId),
      signCount: this.signCount,
      synced: this.synced,
    };
    return JSON.stringify(stored);
  }

  async save(file: string): Promise<void> {
    await fs.writeFile(file, this.serialize(), { mode: 0o600 });
    this.file = file;
  }

  private clientData(type: string, challenge: string, origin: string): Buffer {
    return Buffer.from(JSON.stringify({ type, challenge, origin, crossOrigin: false }), "utf8");
  }

  private rpIdHash(rpId: string): Buffer {
    return crypto.createHash("sha256").update(rpId).digest();
  }

  registration(publicKey: Record<string, unknown>, origin: string) {
    const options = publicKey as { challenge: string; rp: { id: string } };
    const jwk = crypto.createPublicKey(this.privateKey).export({ format: "jwk" }) as { x: string; y: string };
    const coseKey = cbor(new Map<CborValue, CborValue>([
      [1, 2], [3, -7], [-1, 1], [-2, Buffer.from(jwk.x, "base64url")], [-3, Buffer.from(jwk.y, "base64url")],
    ]));
    const idLength = Buffer.alloc(2);
    idLength.writeUInt16BE(this.credentialId.length);
    const counter = Buffer.alloc(4);
    counter.writeUInt32BE(this.signCount);
    const authData = Buffer.concat([
      this.rpIdHash(options.rp.id), Buffer.from([this.flags() | FLAG_AT]), counter, Buffer.alloc(16), idLength, this.credentialId, coseKey,
    ]);
    const attestation = cbor(new Map<CborValue, CborValue>([["fmt", "none"], ["attStmt", new Map()], ["authData", authData]]));
    return {
      id: b64url(this.credentialId),
      rawId: b64url(this.credentialId),
      type: "public-key",
      response: {
        clientDataJSON: b64url(this.clientData("webauthn.create", options.challenge, origin)),
        attestationObject: b64url(attestation),
        transports: ["internal"],
      },
    };
  }

  assertion(publicKey: Record<string, unknown>, origin: string) {
    const options = publicKey as { challenge: string; rpId: string };
    if (!this.synced) {
      this.signCount += 1;
      if (this.file) writeFileSync(this.file, this.serialize(), { mode: 0o600 });
    }
    const counter = Buffer.alloc(4);
    counter.writeUInt32BE(this.signCount);
    const authData = Buffer.concat([this.rpIdHash(options.rpId), Buffer.from([this.flags()]), counter]);
    const clientData = this.clientData("webauthn.get", options.challenge, origin);
    const signature = crypto.sign("sha256", Buffer.concat([authData, crypto.createHash("sha256").update(clientData).digest()]), this.privateKey);
    return {
      id: b64url(this.credentialId),
      rawId: b64url(this.credentialId),
      type: "public-key",
      response: {
        clientDataJSON: b64url(clientData),
        authenticatorData: b64url(authData),
        signature: b64url(signature),
        userHandle: null,
      },
    };
  }
}

// Fenster des Backend-Limits für Step-up-Starts (FLOW_TTL_SECONDS) plus Reserve, Abstand der Versuche
export const STEP_UP_WINDOW_MS = 11 * 60_000;
const STEP_UP_RETRY_MS = 20_000;

// Passkey-Bestätigung (Step-up) für eine Admin-API-Anfrage aus einem API-Kontext (backend
// app/core/admin_step_up.py): Zweck, Methode, Pfad und SHA-256 des Bodys.
export async function stepUpHeaders(
  context: { post: (url: string, options: { data: unknown }) => Promise<{ ok(): boolean; text(): Promise<string>; json(): Promise<any> }> },
  passkey: SoftPasskey,
  origin: string,
  purpose: string,
  method: string,
  path: string,
  body = "",
  maxWaitMs = STEP_UP_WINDOW_MS
): Promise<Record<string, string>> {
  // Testcode: SHA-256 bindet den Request-Body an die Step-up-Bestätigung, kein Passwort-Hash
  // (Code Scanning js/insufficient-password-hash als «used in tests» verworfen)
  const bodySha256 = crypto.createHash("sha256").update(body).digest("hex");
  // Das Backend begrenzt Step-up-Starts je Plattform-Admin (30 je 10 min, festes Fenster ab dem ersten
  // Start, admin_mfa_service.start_step_up). Alle Specs eines Shards teilen sich dieses Konto, und
  // auth.setup.ts verbraucht schon einen Start je Spec-Passkey: je nach Shard-Aufteilung ist das
  // Budget vor den letzten Specs aufgebraucht. Dann bis zum Fensterende warten statt scheitern.
  // maxWaitMs = 0 für Aufräumen nach dem Test (best effort): sofort scheitern statt das Fixture-Timeout
  // (180 s) zu überschreiten.
  const deadline = Date.now() + maxWaitMs;
  let start = await context.post("/api/admin/mfa/step-up/start", { data: { purpose, method, path, body_sha256: bodySha256 } });
  while (!start.ok() && Date.now() < deadline && (await start.text()).includes("rate_limited")) {
    console.log(`[step-up] Budget des Plattform-Admins erschöpft, warte ${STEP_UP_RETRY_MS / 1000} s (${purpose})`);
    await new Promise((resolve) => setTimeout(resolve, STEP_UP_RETRY_MS));
    start = await context.post("/api/admin/mfa/step-up/start", { data: { purpose, method, path, body_sha256: bodySha256 } });
  }
  if (!start.ok()) throw new Error(`step-up start: ${await start.text()}`);
  const { flow_token, public_key } = await start.json();
  const proof = JSON.stringify({ flow_token, credential: passkey.assertion(public_key, origin) });
  return { "X-Hocx-Step-Up": Buffer.from(proof).toString("base64url") };
}

// POST an die Admin-API mit Passkey-Bestätigung genau dieses Bodys (JSON-Text, wie gesendet).
export async function confirmedAdminPost(
  context: { post: (url: string, options: { data: unknown; headers?: Record<string, string> }) => Promise<{ ok(): boolean; status(): number; text(): Promise<string>; json(): Promise<any> }> },
  passkey: SoftPasskey,
  origin: string,
  purpose: string,
  path: string,
  data: unknown
) {
  const body = JSON.stringify(data);
  const headers = await stepUpHeaders(context, passkey, origin, purpose, "POST", path, body);
  return context.post(path, { data: body, headers: { "Content-Type": "application/json", ...headers } });
}
