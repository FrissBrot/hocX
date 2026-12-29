import { randomBytes } from "node:crypto";
import { test, expect, request, type APIRequestContext } from "@playwright/test";

import { authFiles, platformAdminSpecPasskeyFile } from "./auth";
import { withFourEyes } from "./four-eyes";
import { SoftPasskey, stepUpHeaders } from "./soft-passkey";

// Plattform-Admin-Rollen (1.20, RBAC Phase 1): Technik, Abrechnung und Support erreichen genau ihre
// Bereiche, alles andere antwortet 403 (backend core/admin_security.py, require_platform_route_permission).
// Das Anlegen läuft wie im Betrieb: Passkey des Owners, Vier-Augen-Freigabe durch den zweiten Owner
// (four-eyes.ts), erste Anmeldung des neuen Kontos mit eigenem Software-Passkey.
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;
const passkeyFile = platformAdminSpecPasskeyFile("admin-roles");

const ROLES = {
  technical: { allowed: ["/api/admin/system-status", "/api/admin/jobs", "/api/admin/tenants"], denied: ["/api/admin/cashflow/overview", "/api/admin/users", "/api/admin/admins"] },
  billing: { allowed: ["/api/admin/cashflow/overview", "/api/admin/package-requests", "/api/admin/tenants"], denied: ["/api/admin/system-status", "/api/admin/users", "/api/admin/admins"] },
  customer_support: { allowed: ["/api/admin/users", "/api/admin/identity-verification-requests", "/api/admin/tenants"], denied: ["/api/admin/cashflow/overview", "/api/admin/system-status", "/api/admin/admins"] },
} as const;

async function signIn(email: string, password: string): Promise<APIRequestContext> {
  const context = await request.newContext({ baseURL, extraHTTPHeaders: { Origin: origin } });
  const login = await context.post("/api/admin/auth/login", { data: { email, password } });
  expect(login.ok(), await login.text()).toBeTruthy();
  const body = await login.json();
  expect(body.mfa?.status).toBe("setup_required");
  const passkey = SoftPasskey.create();
  const start = await context.post("/api/admin/auth/mfa/passkey/setup/start", { data: { ticket: body.mfa.ticket } });
  expect(start.ok(), await start.text()).toBeTruthy();
  const { flow_token, public_key } = await start.json();
  const complete = await context.post("/api/admin/auth/mfa/passkey/setup/complete", {
    data: { flow_token, label: "E2E Rolle", credential: passkey.registration(public_key, origin) },
  });
  expect(complete.ok(), await complete.text()).toBeTruthy();
  return context;
}

test.describe("Plattform-Admin-Rollen 1.20", () => {
  test.setTimeout(240_000);

  test("Technik, Abrechnung und Support sehen nur ihre Bereiche", async () => {
    const owner = await request.newContext({ baseURL, storageState: authFiles.platformAdmin, extraHTTPHeaders: { Origin: origin } });
    const passkey = await SoftPasskey.load(passkeyFile);
    expect(passkey, "Software-Passkey aus auth.setup.ts fehlt").toBeTruthy();
    const created: string[] = [];
    try {
      for (const [role, expectation] of Object.entries(ROLES)) {
        const email = `rolle-${role}-${Date.now()}@hocx.local`;
        const password = `Rl-${randomBytes(12).toString("base64url")}-7q`;
        const body = JSON.stringify({ email, display_name: `E2E ${role}`, password, role });
        const response = await withFourEyes(
          "admin-roles",
          (headers) => owner.post("/api/admin/admins", { data: body, headers: { "Content-Type": "application/json", ...headers } }),
          async () => {
            const headers = await stepUpHeaders(owner, passkey!, origin, "admin-manage", "POST", "/api/admin/admins", body);
            await passkey!.save(passkeyFile);
            return headers;
          },
        );
        expect(response.ok(), await response.text()).toBeTruthy();
        const admin = await response.json();
        created.push(admin.id);
        expect(admin.roles).toEqual([role]);

        const session = await signIn(email, password);
        try {
          const me = await (await session.get("/api/admin/auth/session")).json();
          expect(me.admin.roles).toEqual([role]);
          for (const path of expectation.allowed) {
            expect((await session.get(path)).status(), `${role} ${path}`).toBe(200);
          }
          for (const path of expectation.denied) {
            const denied = await session.get(path);
            expect(denied.status(), `${role} ${path}`).toBe(403);
            expect((await denied.json()).detail.code).toBe("admin_permission_required");
          }
        } finally {
          await session.dispose();
        }
      }
    } finally {
      // Aufräumen: deaktivieren (kein Vier-Augen nötig), Passkey wie oben
      for (const id of created) {
        const body = JSON.stringify({ is_active: false });
        try {
          const headers = await stepUpHeaders(owner, passkey!, origin, "admin-manage", "PATCH", `/api/admin/admins/${id}`, body, 0);
          const done = await owner.patch(`/api/admin/admins/${id}`, { data: body, headers: { "Content-Type": "application/json", ...headers } });
          if (!done.ok()) console.warn(`[admin-roles] Deaktivieren ${id}: HTTP ${done.status()}`);
        } catch (error) {
          console.warn(`[admin-roles] Deaktivieren ${id} fehlgeschlagen: ${(error as Error).message.slice(0, 120)}`);
        }
        await passkey!.save(passkeyFile);
      }
      await owner.dispose();
    }
  });
});
