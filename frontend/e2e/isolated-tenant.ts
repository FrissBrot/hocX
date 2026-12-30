import { test as base, expect, request as playwrightRequest, type APIRequestContext, type Browser, type BrowserContext } from "@playwright/test";
import crypto, { randomBytes } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";

import { evaluatePassword, PASSWORD_MIN_LENGTH, PASSWORD_MIN_SCORE } from "../lib/password-strength";
import { authFiles, platformAdminSpecPasskeyFile, type PlatformAdminSpecPasskey } from "./auth";
import { authenticate } from "./login";
import { withFourEyes } from "./four-eyes";
import { SoftPasskey, stepUpHeaders } from "./soft-passkey";
import { withTenantStepUp } from "./step-up";
import { zipStore } from "./zip-store";

// Eigener Mandant je Spec-Datei («Option B», hocX 1.14, E2E dauerhaft stabilisieren).
//
// Specs, die mandantenweite Einstellungen, Plan/Features, Rollen, Einrichtung oder Sitzungen ändern
// (oder deren Ergebnis davon abhängt, was andere Specs gleichzeitig am Demo-Mandanten «hocX
// Workspace» tun), nutzen diesen Fixture statt der geteilten Konten aus auth.setup.ts:
//
//   const test = isolatedTest("isolated-kasse", { writer: true });     // statt `test` aus @playwright/test
//   test.use({ role: "writer" });                                       // Konto der `page` (Standard: admin)
//   test("…", async ({ page, browser, tenant }) => { … tenant.newContext(browser, "reader") … });
//
// `tenant` ist ein Worker-Fixture: der Mandant entsteht beim ersten Test der Datei im Worker und wird
// beim Ende des Workers aufgeräumt; `page`/`context` nutzen die Sitzung des Kontos `role`. Hooks
// (`beforeAll`) bekommen `tenant` ebenfalls als Argument.
//
// Ablauf (nur bestehende Produkt-APIs, keine Test-Hintertür, kein docker exec):
//  1. Plattform-Admin (Sitzung aus auth.setup.ts) lädt über «Organisation importieren»
//     (POST /api/admin/tenants/import, Ticket aus /import/authorize, Passkey-Bestätigung mit dem
//     eigenen Software-Passkey der Spec) ein Minimal-Archiv: Organisation, Admin-Rolle und ein
//     Admin-Konto. Das ist der einzige vorhandene Weg, ein Konto MIT Passwort in einer neuen
//     Organisation zu bekommen: das Adminportal legt Konten ohne Passwort an (Einladung per Mail),
//     und der E2E-Stack hat keinen Mailempfang. Der Passwort-Hash entsteht hier zur Laufzeit aus einem
//     Zufallswert (PBKDF2 wie backend core/security.py), es steht nichts davon im Repo.
//  2. Plan und Features wie beim Demo-Mandanten (PATCH .../subscription, PUT .../features), plus die
//     in den Optionen verlangten.
//  3. Admin meldet sich an und richtet TOTP ein (login.ts, wie auth.setup.ts); Writer/Leser legt der
//     Admin über POST /api/users an (wie ein Verein es tut) und melden sich per Passwort an.
//  4. dispose(): Organisation zur Löschung vormerken (DELETE /api/admin/tenants/{id}, Passkey-
//     Bestätigung «tenant-delete»). Die endgültige Löschung erledigt der Job nach der Löschfrist;
//     die Namen sind eindeutig («E2E Isoliert <spec> <Zeit>»), es bleibt also nichts Störendes zurück.
//
// Jede Spec-Datei hat einen eigenen Software-Passkey (auth.ts, platformAdminSpecPasskeys): ein geteilter
// Signaturzähler über parallele Worker sperrt den Passkey als möglichen Klon.
// Dauer: Import ca. 2 bis 4 s, je Konto ein Login mit PBKDF2 (ca. 0.5 s); Ziel unter 10 s je Datei.

export type IsolatedRole = "admin" | "writer" | "reader";
export type IsolatedSpec = Extract<PlatformAdminSpecPasskey, `isolated-${string}`>;

export type IsolatedAccount = { email: string; password: string; displayName: string; authFile: string };

export type IsolatedTenant = {
  /** Öffentliche ID der Organisation (wie `current_tenant.id` der Sitzung). */
  id: string;
  name: string;
  accounts: Partial<Record<IsolatedRole, IsolatedAccount>>;
  /** API-Kontext mit der Sitzung des Kontos (selber Cookie-Speicher wie ein Browser; mit dispose() freigeben). */
  api(role: IsolatedRole): Promise<APIRequestContext>;
  /** Browser-Kontext mit der Sitzung des Kontos. */
  newContext(browser: Browser, role: IsolatedRole, options?: Parameters<Browser["newContext"]>[0]): Promise<BrowserContext>;
  dispose(): Promise<void>;
};

export type IsolatedOptions = {
  writer?: boolean;
  reader?: boolean;
  /** Zusätzlich zu den Features des Demo-Mandanten gebuchte Feature-Codes (z. B. "custom_roles"). */
  features?: string[];
};

const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;
const DEMO_TENANT_NAME = "hocX Workspace";
const IMPORT_TICKET_HEADER = "X-Hocx-Import-Ticket";
// Wie backend core/security.py (PASSWORD_SCHEME, PASSWORD_ITERATIONS)
const PASSWORD_SCHEME = "pbkdf2_sha256";
const PASSWORD_ITERATIONS = 600_000;

/** Pfad der gespeicherten Sitzung (für `test.use({ storageState })`; die Datei entsteht in beforeAll). */
export function isolatedAuthFile(spec: IsolatedSpec, role: IsolatedRole): string {
  return `e2e/.auth/isolated/${spec}-${role}.json`;
}

function passwordHash(password: string): string {
  const salt = randomBytes(16);
  const key = crypto.pbkdf2Sync(password, salt, PASSWORD_ITERATIONS, 32, "sha256");
  return `${PASSWORD_SCHEME}$${PASSWORD_ITERATIONS}$${salt.toString("base64")}$${key.toString("base64")}`;
}

// Zufallswert zur Laufzeit (SECURITY-RULES 5.1). Zufällige Zeichenfolgen treffen die Passwortregel
// gelegentlich zufällig («aaa», Folge «abcde», Wortteil, Namensteil nach Leet-Rückführung): darum mit
// derselben Regel wie im Backend prüfen und bei Treffer neu würfeln, statt password_weak zu riskieren.
function randomPassword(personal: ReadonlyArray<string | null | undefined> = []): string {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    const candidate = `Zq${randomBytes(15).toString("base64url")}-9a`;
    const strength = evaluatePassword(candidate, personal);
    if (strength.length >= PASSWORD_MIN_LENGTH && strength.score >= PASSWORD_MIN_SCORE && !strength.guessable) return candidate;
  }
  throw new Error("Kein zulässiges Testpasswort erzeugt");
}

function manifestArchive(name: string, admin: IsolatedAccount): Buffer {
  const [firstName, ...rest] = admin.displayName.split(" ");
  const manifest = {
    format_version: 10,
    tables: {
      // Bussen an wie beim Demo-Mandanten (1.15: neue Organisationen starten mit Bussen aus)
      tenant: { name, fines_enabled: true },
      // Die Standardrollen legt der Trigger beim Anlegen an; «admin» bleibt unverändert übernommen
      tenant_role: [{ id: 1, system_key: "admin" }],
      app_user: [{
        id: 1,
        public_id: crypto.randomUUID(),
        first_name: firstName,
        last_name: rest.join(" ") || null,
        display_name: admin.displayName,
        email: admin.email,
        password_hash: passwordHash(admin.password),
        login_enabled: true,
        is_active: true,
        preferred_language: "de",
        role_refs: [1],
      }],
    },
  };
  return zipStore({ "manifest.json": JSON.stringify(manifest) });
}

async function ok<T = Record<string, any>>(response: { ok(): boolean; text(): Promise<string>; json(): Promise<any>; url(): string }, what: string): Promise<T> { // eslint-disable-line @typescript-eslint/no-explicit-any
  expect(response.ok(), `${what}: ${await response.text()}`).toBeTruthy();
  return (await response.json()) as T;
}

export async function createIsolatedTenant(spec: IsolatedSpec, options: IsolatedOptions = {}): Promise<IsolatedTenant> {
  const passkeyFile = platformAdminSpecPasskeyFile(spec);
  const passkey = await SoftPasskey.load(passkeyFile);
  if (!passkey) throw new Error(`Software-Passkey ${passkeyFile} fehlt (auth.setup.ts legt ihn an, siehe platformAdminSpecPasskeys in auth.ts)`);
  const platform = await playwrightRequest.newContext({ baseURL, storageState: authFiles.platformAdmin, extraHTTPHeaders: { Origin: origin } });
  const opened: APIRequestContext[] = [];
  const suffix = `${Date.now()}`;
  const name = `E2E Isoliert ${spec.replace(/^isolated-/, "")} ${suffix}`;
  const slug = spec.replace(/^isolated-/, "");
  const accounts: IsolatedTenant["accounts"] = {
    admin: { email: `iso-${slug}-admin-${suffix}@example.invalid`, password: randomPassword([`iso-${slug}-admin-${suffix}@example.invalid`, "Iso Admin", name]), displayName: "Iso Admin", authFile: isolatedAuthFile(spec, "admin") },
  };
  await fs.mkdir(path.dirname(accounts.admin!.authFile), { recursive: true });

  // Plattform-Admin-Aufruf mit Passkey-Bestätigung (Methode, Pfad und Body sind gebunden)
  const confirmed = async (purpose: string, method: string, apiPath: string, body = "", maxWaitMs?: number) => {
    const headers = await stepUpHeaders(platform, passkey, origin, purpose, method, apiPath, body, maxWaitMs);
    await passkey.save(passkeyFile);
    return headers;
  };

  // 1. Organisation mit Admin-Konto über den Import anlegen
  // Ticket gilt nur für genau diese Datei (B-09): SHA-256 und Grösse des Archivs
  const archive = manifestArchive(name, accounts.admin!);
  const fileSha256 = crypto.createHash("sha256").update(archive).digest("hex");
  const authorizeBody = JSON.stringify({ new_name: name, file_sha256: fileSha256, file_size: archive.length });
  const authorize = await platform.post("/api/admin/tenants/import/authorize", {
    data: authorizeBody,
    headers: { "Content-Type": "application/json", ...(await confirmed("tenant-import", "POST", "/api/admin/tenants/import/authorize", authorizeBody)) },
  });
  const { ticket } = await ok<{ ticket: string }>(authorize, "Import freigeben");
  const imported = await platform.post("/api/admin/tenants/import", {
    headers: { [IMPORT_TICKET_HEADER]: ticket },
    multipart: { new_name: name, file: { name: "isolated.zip", mimeType: "application/zip", buffer: archive } },
    timeout: 120_000,
  });
  const result = await ok<{ tenant: { id: string }; warnings: string[] }>(imported, "Organisation importieren");
  const tenantId = result.tenant.id;
  expect(result.warnings, "Import-Warnungen").toEqual([]);

  const dispose = async () => {
    try {
      const deletePath = `/api/admin/tenants/${tenantId}`;
      // Ohne Warten auf das Step-up-Budget: Abbau im Teardown darf das Fixture-Timeout nicht reissen
      // (CI 1.19: Shard mit erschöpftem Budget scheiterte im Teardown, nicht im Test)
      // Vormerken zur Löschung ist Vier-Augen (1.20): der zweite Owner gibt frei, dann erneut
      await withFourEyes(spec, (headers) => platform.delete(deletePath, { headers }), () => confirmed("tenant-delete", "DELETE", deletePath, "", 0));
    } catch {
      // Aufräumen ist best effort: der Name ist eindeutig, die Organisation stört niemanden
    } finally {
      for (const context of opened) await context.dispose().catch(() => undefined);
      await platform.dispose();
    }
  };

  try {
    // 2. Plan und Features wie beim Demo-Mandanten, dazu die verlangten
    const list = await ok<{ items: Array<Record<string, any>> }>(await platform.get(`/api/admin/tenants?q=${encodeURIComponent(DEMO_TENANT_NAME)}`), "Demo-Mandant lesen"); // eslint-disable-line @typescript-eslint/no-explicit-any
    const demo = list.items.find((entry) => entry.name === DEMO_TENANT_NAME);
    expect(demo, `Demo-Mandant «${DEMO_TENANT_NAME}» fehlt`).toBeTruthy();
    if (demo!.plan_code) {
      await ok(await platform.patch(`/api/admin/tenants/${tenantId}/subscription`, {
        data: { plan_code: demo!.plan_code, billing_cycle: demo!.billing_cycle, user_limit_override: demo!.user_limit_override },
      }), "Plan buchen");
    }
    const enabled = [...new Set([...(demo!.enabled_features as string[]), ...(options.features ?? [])])];
    await ok(await platform.put(`/api/admin/tenants/${tenantId}/features`, {
      data: { enabled_codes: enabled, read_only_codes: (demo!.read_only_features as string[]) ?? [] },
    }), "Features buchen");

    // 3. Admin anmelden (TOTP-Einrichtung wie in auth.setup.ts), weitere Konten legt der Admin an
    const adminLogin = await authenticate(accounts.admin!.email, accounts.admin!.authFile, accounts.admin!.password);
    opened.push(adminLogin);
    const adminApi = await playwrightRequest.newContext({ baseURL, storageState: accounts.admin!.authFile, extraHTTPHeaders: { Origin: origin } });
    opened.push(adminApi);
    const roles = await ok<Array<{ id: string; system_key: string | null }>>(await adminApi.get("/api/roles"), "Rollen lesen");
    const extra: IsolatedRole[] = [...(options.writer ? (["writer"] as const) : []), ...(options.reader ? (["reader"] as const) : [])];
    for (const role of extra) {
      const email = `iso-${slug}-${role}-${suffix}@example.invalid`;
      const displayName = `Iso ${role === "writer" ? "Writer" : "Leser"}`;
      const account: IsolatedAccount = { email, password: randomPassword([email, displayName, name]), displayName, authFile: isolatedAuthFile(spec, role) };
      const systemRole = roles.find((entry) => entry.system_key === role); // rbac-ok: Testdaten, Standardrolle des neuen Mandanten
      expect(systemRole, `Standardrolle ${role}`).toBeTruthy();
      const [firstName, lastName] = account.displayName.split(" ");
      const created = await withTenantStepUp(adminApi, accounts.admin!.email, () =>
        adminApi.post("/api/users", {
          data: { first_name: firstName, last_name: lastName, display_name: account.displayName, email: account.email, password: account.password, login_enabled: true, role_ids: [systemRole!.id] },
        }));
      await ok(created, `Konto ${role} anlegen`);
      opened.push(await authenticate(account.email, account.authFile, account.password));
      accounts[role] = account;
    }
  } catch (error) {
    await dispose();
    throw error;
  }

  return {
    id: tenantId,
    name,
    accounts,
    async api(role) {
      const account = accounts[role];
      if (!account) throw new Error(`Isolierte Organisation hat kein Konto «${role}» (Option ${role} setzen)`);
      const context = await playwrightRequest.newContext({ baseURL, storageState: account.authFile, extraHTTPHeaders: { Origin: origin } });
      opened.push(context);
      return context;
    },
    async newContext(browser, role, contextOptions = {}) {
      const account = accounts[role];
      if (!account) throw new Error(`Isolierte Organisation hat kein Konto «${role}» (Option ${role} setzen)`);
      return browser.newContext({ ...contextOptions, storageState: account.authFile });
    },
    dispose,
  };
}

/**
 * `test` mit eigenem Mandanten für diese Spec-Datei: Worker-Fixture `tenant`, Option `role` (Konto, mit dem
 * `page`/`context` angemeldet sind). Jede Spec-Datei braucht einen eigenen `spec`-Namen (eigener Passkey).
 */
export function isolatedTest(spec: IsolatedSpec, options: IsolatedOptions = {}) {
  return base.extend<{ role: IsolatedRole }, { tenant: IsolatedTenant }>({
    tenant: [
      async ({}, use) => { // eslint-disable-line no-empty-pattern
        const tenant = await createIsolatedTenant(spec, options);
        try {
          await use(tenant);
        } finally {
          await tenant.dispose();
        }
      },
      { scope: "worker", timeout: 180_000 },
    ],
    role: ["admin", { option: true }],
    storageState: async ({ tenant, role }, use) => {
      const account = tenant.accounts[role];
      if (!account) throw new Error(`Isolierte Organisation hat kein Konto «${role}» (Option writer/reader setzen)`);
      await use(account.authFile);
    },
  });
}
