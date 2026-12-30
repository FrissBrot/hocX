import fs from "node:fs/promises";
import { test, expect, request, type APIRequestContext } from "@playwright/test";

import { SoftPasskey } from "./soft-passkey";

// Plattform-Admin-Rollen (1.20, RBAC Phase 1): Technik, Abrechnung und Support erreichen genau ihre
// Bereiche, alles andere antwortet 403 (backend core/admin_security.py, require_platform_route_permission).
// Die Konten legt scripts/e2e.sh über die Admin-CLI an (seed_platform_role_admins): so verbraucht die
// Spec kein Passkey-Budget des Owners. Das Anlegen mit Vier-Augen-Freigabe prüft admin-passkey.spec.ts.
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;

const ROLES = {
  technical: { allowed: ["/api/admin/system-status", "/api/admin/jobs", "/api/admin/tenants"], denied: ["/api/admin/cashflow/overview", "/api/admin/users", "/api/admin/admins"] },
  billing: { allowed: ["/api/admin/cashflow/overview", "/api/admin/package-requests", "/api/admin/tenants"], denied: ["/api/admin/system-status", "/api/admin/users", "/api/admin/admins"] },
  customer_support: { allowed: ["/api/admin/users", "/api/admin/identity-verification-requests", "/api/admin/tenants"], denied: ["/api/admin/cashflow/overview", "/api/admin/system-status", "/api/admin/admins"] },
} as const;

/** Anmeldung mit Passwort und Software-Passkey: beim ersten Lauf Ersteinrichtung, danach Bestätigung. */
async function signIn(name: string): Promise<APIRequestContext> {
  const password = (await fs.readFile(`e2e/.auth/${name}-password`, "utf-8")).trim();
  const passkeyFile = `e2e/.auth/${name}-passkey.json`;
  const context = await request.newContext({ baseURL, extraHTTPHeaders: { Origin: origin } });
  const login = await context.post("/api/admin/auth/login", { data: { email: `${name}@hocx.local`, password } });
  expect(login.ok(), await login.text()).toBeTruthy();
  const body = await login.json();
  if (body.mfa?.status === "setup_required") {
    const passkey = SoftPasskey.create();
    const start = await context.post("/api/admin/auth/mfa/passkey/setup/start", { data: { ticket: body.mfa.ticket } });
    expect(start.ok(), await start.text()).toBeTruthy();
    const { flow_token, public_key } = await start.json();
    const complete = await context.post("/api/admin/auth/mfa/passkey/setup/complete", {
      data: { flow_token, label: "E2E Rolle", credential: passkey.registration(public_key, origin) },
    });
    expect(complete.ok(), await complete.text()).toBeTruthy();
    await passkey.save(passkeyFile);
  } else {
    expect(body.mfa?.status).toBe("verification_required");
    const passkey = await SoftPasskey.load(passkeyFile);
    expect(passkey, `${passkeyFile} fehlt (E2E-Stack neu aufsetzen)`).toBeTruthy();
    const start = await context.post("/api/admin/auth/mfa/passkey/start", { data: { ticket: body.mfa.ticket } });
    expect(start.ok(), await start.text()).toBeTruthy();
    const { flow_token, public_key } = await start.json();
    const verify = await context.post("/api/admin/auth/mfa/passkey/verify", { data: { flow_token, credential: passkey!.assertion(public_key, origin) } });
    expect(verify.ok(), await verify.text()).toBeTruthy();
    await passkey!.save(passkeyFile);
  }
  return context;
}

test.describe("Plattform-Admin-Rollen 1.20", () => {
  for (const [role, expectation] of Object.entries(ROLES)) {
    test(`${role} sieht nur seine Bereiche`, async () => {
      const session = await signIn(`platform-${role.replace(/_/g, "-")}`);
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
    });
  }
});
