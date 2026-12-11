import type { APIRequestContext, Page } from "@playwright/test";
import { SoftPasskey } from "./soft-passkey";

// Passkey-Pflicht für Admins (1.15, backend core/passkey_policy.py): Mandantenkonten mit
// Verwaltungsrechten melden sich nur noch mit Passkey an und bestätigen nur noch damit. Die
// E2E-Konten bekommen dafür einen synchronisierten Software-Passkey (Zähler 0, BE/BS gesetzt): so
// teilen sich parallele Worker denselben Schlüssel, ohne dass das Backend ihn als Klon sperrt.
// Datei je Konto in e2e/.auth (gitignored), zusätzlich im Speicher dieses Prozesses.

const passkeys = new Map<string, SoftPasskey>();

export function tenantPasskeyFile(email: string): string {
  return `e2e/.auth/tenant-passkey-${email.replace(/[^a-z0-9]+/gi, "_")}.json`;
}

export async function tenantPasskey(email: string): Promise<SoftPasskey | null> {
  const known = passkeys.get(email);
  if (known) return known;
  const loaded = await SoftPasskey.load(tenantPasskeyFile(email));
  if (loaded) passkeys.set(email, loaded);
  return loaded;
}

export async function rememberTenantPasskey(email: string, passkey: SoftPasskey): Promise<void> {
  passkeys.set(email, passkey);
  await passkey.save(tenantPasskeyFile(email));
}

function originOf(context: { baseURL?: string } | undefined): string {
  return new URL(process.env.PLAYWRIGHT_BASE_URL ?? context?.baseURL ?? "http://localhost").origin;
}

export function e2eOrigin(): string {
  return originOf(undefined);
}

/** Passkey im Login einrichten (Ticket aus /api/auth/login, Status setup_required). */
export async function setUpTenantPasskey(context: APIRequestContext, email: string, ticket: string) {
  const passkey = SoftPasskey.create({ synced: true });
  const start = await context.post("/api/auth/mfa/passkeys/setup/start", { data: { ticket } });
  if (!start.ok()) throw new Error(`Passkey-Einrichtung für ${email}: ${await start.text()}`);
  const { flow_token, public_key } = await start.json();
  const complete = await context.post("/api/auth/mfa/passkeys/setup/complete", {
    data: { flow_token, label: "E2E-Software-Passkey", credential: passkey.registration(public_key, e2eOrigin()) },
  });
  if (!complete.ok()) throw new Error(`Passkey-Einrichtung für ${email}: ${await complete.text()}`);
  await rememberTenantPasskey(email, passkey);
}

/** Anmeldung mit dem gemerkten Passkey (Status verification_required). */
export async function verifyTenantPasskey(context: APIRequestContext, email: string, ticket: string) {
  const passkey = await tenantPasskey(email);
  if (!passkey) throw new Error(`Kein Software-Passkey für ${email} (${tenantPasskeyFile(email)})`);
  const start = await context.post("/api/auth/mfa/passkeys/assertion/start", { data: { ticket } });
  if (!start.ok()) throw new Error(`Passkey-Anmeldung für ${email}: ${await start.text()}`);
  const { flow_token, public_key } = await start.json();
  const verify = await context.post("/api/auth/mfa/passkeys/assertion/verify", {
    data: { flow_token, credential: passkey.assertion(public_key, e2eOrigin()) },
  });
  if (!verify.ok()) throw new Error(`Passkey-Anmeldung für ${email}: ${await verify.text()}`);
}

/** Step-up per Passkey (backend step_up_service.py), optional an genau eine Anfrage gebunden. */
export async function tenantPasskeyStepUp(
  context: APIRequestContext,
  email: string,
  binding?: { method: string; path: string; body_sha256: string },
  headers?: Record<string, string>,
): Promise<string | null> {
  const passkey = await tenantPasskey(email);
  if (!passkey) throw new Error(`Kein Software-Passkey für ${email}`);
  const start = await context.post("/api/auth/step-up/passkey/start", { headers });
  if (!start.ok()) throw new Error(`Step-up-Start für ${email}: ${await start.text()}`);
  const { flow_token, public_key } = await start.json();
  const confirm = await context.post("/api/auth/step-up", {
    data: { method: "passkey", flow_token, credential: passkey.assertion(public_key, e2eOrigin()), ...(binding ? { binding } : {}) },
    headers,
  });
  if (!confirm.ok()) throw new Error(`Step-up per Passkey für ${email}: ${await confirm.text()}`);
  return binding ? ((await confirm.json()) as { confirmation: string }).confirmation : null;
}

/** Im Browser: navigator.credentials.get() mit dem Software-Passkey beantworten (Dialog
 * «Identität bestätigen», Passkey-Anmeldung). Kein CDP-Authenticator: dessen Zähler stiege und
 * kollidierte mit den API-Kontexten anderer Worker, die denselben synchronisierten Passkey nutzen. */
export async function answerPasskeyInPage(page: Page, email: string): Promise<void> {
  const passkey = await tenantPasskey(email);
  if (!passkey) throw new Error(`Kein Software-Passkey für ${email}`);
  const origin = new URL(page.url()).origin;
  const name = "__hocxSoftPasskeyAssertion";
  try {
    await page.exposeFunction(name, (publicKey: { challenge: string; rpId: string }) => passkey.assertion(publicKey, origin));
  } catch {
    // schon für diese Seite registriert
  }
  await page.evaluate((fn) => {
    const toB64 = (buffer: ArrayBuffer | ArrayBufferView) => {
      const bytes = buffer instanceof ArrayBuffer ? new Uint8Array(buffer) : new Uint8Array(buffer.buffer, buffer.byteOffset, buffer.byteLength);
      let binary = "";
      bytes.forEach((byte) => { binary += String.fromCharCode(byte); });
      return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
    };
    const fromB64 = (value: string) => {
      const padded = value.replace(/-/g, "+").replace(/_/g, "/").padEnd(value.length + ((4 - (value.length % 4)) % 4), "=");
      return Uint8Array.from(atob(padded), (char) => char.charCodeAt(0)).buffer;
    };
    const bridge = (window as unknown as Record<string, (options: unknown) => Promise<any>>)[fn];
    navigator.credentials.get = async (options?: CredentialRequestOptions) => {
      const publicKey = options!.publicKey!;
      const answer = await bridge({ challenge: toB64(publicKey.challenge as ArrayBuffer), rpId: publicKey.rpId });
      return {
        id: answer.id,
        rawId: fromB64(answer.rawId),
        type: "public-key",
        response: {
          clientDataJSON: fromB64(answer.response.clientDataJSON),
          authenticatorData: fromB64(answer.response.authenticatorData),
          signature: fromB64(answer.response.signature),
          userHandle: null,
        },
      } as unknown as Credential;
    };
  }, name);
}
