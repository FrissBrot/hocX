import { test as setup, expect, request, type APIRequestContext } from "@playwright/test";
import { readFileSync } from "node:fs";
import fs from "node:fs/promises";
import path from "node:path";
import { authFiles, platformAdminPasskeyFile, platformAdminSpecPasskeyFile, platformAdminSpecPasskeys, tenantTotpFile } from "./auth";
import { SoftPasskey, stepUpHeaders } from "./soft-passkey";
import { authenticate, totpFactors } from "./login";
import { parseShard, shardSpecFiles } from "./shard";

const tenantTwoEmail = "reader-regional@hocx.local";
// Das Konto legt scripts/e2e.sh nach dem Start über die Admin-CLI an (das Admin-Panel setzt seit
// 1.5.1 keine Passwörter mehr); das zur Laufzeit erzeugte Passwort liegt in e2e/.auth (gitignored).
const tenantTwoPasswordFile = "e2e/.auth/tenant-two-password";

// Plattform-Admin: Passwort + Passkey (kein TOTP mehr, backend admin_mfa_service.py). Ohne Passkey
// kommt "setup_required" (Trust on first use), danach "verification_required". Der Software-Passkey
// (soft-passkey.ts) wird neben den Sessions gespeichert, damit ein späterer Lauf gegen denselben
// E2E-Stack sich wieder anmelden kann.
async function authenticateAdmin(email: string, file: string) {
  const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
  const origin = new URL(baseURL).origin;
  // Origin wie im Browser: daraus leitet das Backend ohne Admin-Domain RP-ID und Origin ab.
  const context = await request.newContext({ baseURL, extraHTTPHeaders: { Origin: origin } });
  const response = await context.post("/api/admin/auth/login", { data: { email, password: process.env.E2E_USER_PASSWORD ?? "ChangeMe123!" } });
  expect(response.ok(), await response.text()).toBeTruthy();
  const body = await response.json();
  let freshPasskey = false;

  if (body.mfa?.status === "setup_required") {
    const passkey = SoftPasskey.create();
    const start = await context.post("/api/admin/auth/mfa/passkey/setup/start", { data: { ticket: body.mfa.ticket } });
    expect(start.ok(), await start.text()).toBeTruthy();
    const { flow_token, public_key } = await start.json();
    const complete = await context.post("/api/admin/auth/mfa/passkey/setup/complete", {
      data: { flow_token, label: "E2E-Software-Passkey", credential: passkey.registration(public_key, origin) },
    });
    expect(complete.ok(), await complete.text()).toBeTruthy();
    await passkey.save(platformAdminPasskeyFile);
    freshPasskey = true;
  } else if (body.mfa?.status === "verification_required") {
    const passkey = await SoftPasskey.load(platformAdminPasskeyFile);
    if (!passkey) throw new Error(`${email} hat schon einen Passkey, ${platformAdminPasskeyFile} fehlt (E2E-Stack neu aufsetzen)`);
    const start = await context.post("/api/admin/auth/mfa/passkey/start", { data: { ticket: body.mfa.ticket } });
    expect(start.ok(), await start.text()).toBeTruthy();
    const { flow_token, public_key } = await start.json();
    const verify = await context.post("/api/admin/auth/mfa/passkey/verify", {
      data: { flow_token, credential: passkey.assertion(public_key, origin) },
    });
    expect(verify.ok(), await verify.text()).toBeTruthy();
    await passkey.save(platformAdminPasskeyFile);
  } else if (body.mfa) {
    throw new Error(`Unexpected admin MFA state for ${email}: ${body.mfa.status}`);
  }

  await registerSpecPasskeys(context, origin, freshPasskey);
  await context.storageState({ path: file });
  return context;
}

// Nur Passkeys der Specs, die in diesem Shard laufen (Spec-Datei nennt den Schlüssel als Literal, direkt
// oder über createIsolatedTenant). Jede Registrierung kostet einen Step-up-Start, das Backend erlaubt
// 30 je 10 min und Plattform-Admin - alle ~20 Passkeys in jedem Shard liessen am Ende eines Shards zu
// wenig Budget übrig (storage-quota/storage-usage/nonprofit warteten bis ins Timeout, int-CI 29.12.).
function neededSpecPasskeys(): readonly (typeof platformAdminSpecPasskeys)[number][] {
  const dir = path.join(__dirname);
  const sources = shardSpecFiles(dir, parseShard(process.env.E2E_SHARD)).map((file) => readFileSync(path.join(dir, file), "utf8"));
  return platformAdminSpecPasskeys.filter((spec) => sources.some((source) => source.includes(`"${spec}"`)));
}

// Je Spec ein eigener weiterer Passkey (auth.ts, platformAdminSpecPasskeys), bestätigt mit dem
// Passkey aus der Anmeldung. Neu nach einem frisch eingerichteten Konto, sonst nur fehlende.
async function registerSpecPasskeys(context: APIRequestContext, origin: string, fresh: boolean) {
  const owner = await SoftPasskey.load(platformAdminPasskeyFile);
  if (!owner) throw new Error(`${platformAdminPasskeyFile} fehlt`);
  for (const spec of neededSpecPasskeys()) {
    const file = platformAdminSpecPasskeyFile(spec);
    if (!fresh && (await SoftPasskey.load(file))) continue;
    const passkey = SoftPasskey.create();
    const headers = await stepUpHeaders(context, owner, origin, "passkey-manage", "POST", "/api/admin/mfa/passkeys/start");
    await owner.save(platformAdminPasskeyFile);
    const start = await context.post("/api/admin/mfa/passkeys/start", { headers });
    expect(start.ok(), await start.text()).toBeTruthy();
    const { flow_token, public_key } = await start.json();
    const complete = await context.post("/api/admin/mfa/passkeys/complete", {
      data: { flow_token, label: `E2E-Passkey ${spec}`, credential: passkey.registration(public_key, origin) },
    });
    expect(complete.ok(), await complete.text()).toBeTruthy();
    await passkey.save(file);
  }
}

setup("creates reproducible role and tenant sessions", async () => {
  // Default 45s (playwright.config.ts) can be too tight when the tenant logins below have to wait
  // out a TOTP anti-replay window (up to 30s, see totp.ts).
  setup.setTimeout(90_000);
  await fs.mkdir("e2e/.auth", { recursive: true });
  const admin = await authenticate(process.env.E2E_USER_EMAIL ?? "admin@hocx.local", authFiles.admin);
  // Bussen ein-/ausschaltbar (1.15): neue Organisationen starten mit ausgeschalteten Bussen. Die
  // Demo-Organisation schaltet sie über denselben Weg wie in der App ein (Einstellungen › Finanzen),
  // damit die Bussen-Specs (Kasse, Pendenzen-Bussen, Protokolle) wie bisher laufen.
  const fines = await admin.put("/api/finance-settings/fines", { data: { enabled: true } });
  expect(fines.ok(), await fines.text()).toBeTruthy();
  await admin.dispose();
  await (await authenticate("writer@hocx.local", authFiles.writer)).dispose();
  await (await authenticate("reader@hocx.local", authFiles.reader)).dispose();
  await fs.writeFile(tenantTotpFile, JSON.stringify(Object.fromEntries([...totpFactors].map(([email, factor]) => [email, factor.secret]))), { mode: 0o600 });
  const platformAdmin = await authenticateAdmin("platform-admin@hocx.local", authFiles.platformAdmin);

  // Jedes Konto gehört genau einem Mandanten, ein Konto mit "zweitem Mandanten" gibt es nicht
  // mehr. Für die Mandantengrenz-Specs (authFiles.tenantTwo) gibt es einen Leser im zweiten
  // Demo-Mandanten (angelegt von scripts/e2e.sh über die Admin-CLI).
  const tenants = await (await platformAdmin.get("/api/admin/tenants")).json();
  const regional = tenants.items.find((entry: { name: string }) => entry.name === "Regional Workspace");
  expect(regional, "Demo-Mandant 'Regional Workspace' fehlt").toBeTruthy();
  await platformAdmin.dispose();
  const tenantTwoPassword = (await fs.readFile(tenantTwoPasswordFile, "utf-8")).trim();

  const tenantContext = await authenticate(tenantTwoEmail, authFiles.tenantTwo, tenantTwoPassword);
  const session = await (await tenantContext.get("/api/auth/session")).json();
  expect(session.current_tenant.id).toBe(regional.id);
  expect(session.roles.map((role: { system_key: string | null }) => role.system_key)).toEqual(["reader"]);
  expect(session.permissions).toContain("meetings.read");
  expect(session.permissions).not.toContain("meetings.edit");
  await tenantContext.dispose();
});
