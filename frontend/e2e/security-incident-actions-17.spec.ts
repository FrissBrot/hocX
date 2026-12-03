import { mkdirSync } from "node:fs";
import { test, expect, request, type Page } from "@playwright/test";

import { authFiles, platformAdminSpecPasskeyFile } from "./auth";
import { SoftPasskey, stepUpHeaders } from "./soft-passkey";

// Sicherheitsbereich 1.7: gebündelte Regeln und Aktionen im Vorfall (Mandanten informieren,
// Gerät/Passkey widerrufen, Admin-Sessions beenden, «Das war ich» - seit 1.12 ohne Passkey). Eigener Passkey dieser Spec.
//
// Ein echter Admin-Vorfall bräuchte Anmeldungen des E2E-Plattform-Admins von fremden Geräten; ein
// echtes «Sessions beenden» oder «Passkey sperren» würde zudem die Sitzung und den Passkey aller
// anderen Specs beenden. Darum: Rolle und Passkey-Pflicht der neuen Routen echt gegen das Backend,
// die Bedienung der Aktionen (Tastatur, Bestätigungen, gesendete Daten, Darstellung) mit
// nachgestellten Vorfällen. Die fachlichen Regeln testet pytest (test_security_incident_actions_17.py).
const passkeyFile = platformAdminSpecPasskeyFile("incident-actions");
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;
const SHOTS = "test-results/incident-actions-17";
const ID = 9001;
const me = "0e742723-9159-46cb-9d6d-ce550821b901";
const tenantA = "5b2f6d90-e1a2-4c3b-8d7f-6e5a4b3c2d01";
const tenantB = "5b2f6d90-e1a2-4c3b-8d7f-6e5a4b3c2d02";
// Netz-Pseudonym (erfunden)
const NET = "netz-pseudonym-1";

function detail(kind: "admin" | "net" | "account") {
  const now = Date.now();
  const iso = (offset: number) => new Date(now + offset).toISOString();
  const rule = kind === "admin" ? "admin_mfa" : kind === "account" ? "account_attack" : "spraying";
  return {
    id: ID, key: `auth:${rule}:x`, rule, rules: kind === "admin" ? ["admin_mfa", "admin_new_device"] : kind === "net" ? ["spraying", "network"] : [rule],
    subject: kind === "admin" ? "1" : NET, subject_label: kind === "admin" ? "E2E Admin" : null,
    severity: "critical", status: "new", active: true, trigger_count: 2, first_seen_at: iso(-40 * 60_000), last_triggered_at: iso(-60_000),
    cleared_at: null, acknowledged_at: null, closed_at: null, updated_at: iso(-60_000), assignee: null, tenant: null, window_minutes: 15,
    spark: [0, 1, 2, 4, 6, 3, 1, 0, 0, 2, 5, 3], window: { start: iso(-55 * 60_000), end: iso(0) },
    facts: { events: 42, failures: 30, blocked: 4, challenged: 2, successes: 1, accounts: 7, networks: 1, tenants: 2, countries: 1 },
    max_risk: 80, stage: 3,
    participants: { networks: [{ key: NET, events: 42, failures: 30, country: "NL" }], accounts: [],
      tenants: kind === "net" ? [{ id: tenantA, name: "Pfadi Falkenstein", events: 20, failures: 18, accounts: 4 }, { id: tenantB, name: "Jungwacht Sursee", events: 12, failures: 9, accounts: 3 }] : [],
      countries: [{ code: "NL", events: 42, failures: 30 }] },
    reasons: [{ code: "new_device", count: 30, weight: 10 }],
    timeline: [
      { kind: "activity", id: 1, at: iso(-40 * 60_000), type: "triggered", admin: null, from: null, to: "critical", note: null },
      { kind: "activity", id: 2, at: iso(-30 * 60_000), type: "rule_added", admin: null, from: null, to: kind === "admin" ? "admin_new_device" : "network", note: null },
    ],
    notes: [], assignees: [{ id: me, name: "E2E Admin" }], can_block: kind === "net", event_filter: {}, me,
    actions: {
      notify_tenants: kind === "net" ? [
        { id: tenantA, name: "Pfadi Falkenstein", failures: 18, accounts: 4, notified_at: null },
        { id: tenantB, name: "Jungwacht Sursee", failures: 9, accounts: 3, notified_at: null },
      ] : [],
      revoke_device: kind === "admin" ? "passkey" : kind === "account" ? "device" : null,
      end_admin_sessions: kind === "admin",
      self_confirm: kind === "admin",
    },
  };
}

type Posted = { path: string; body: unknown; stepUp: boolean };

async function mockIncident(page: Page, kind: "admin" | "net" | "account"): Promise<Posted[]> {
  const posted: Posted[] = [];
  await page.addInitScript(() => {
    const one = new Uint8Array([1]).buffer;
    Object.defineProperty(navigator.credentials, "get", {
      configurable: true,
      value: async () => ({ id: "AQ", rawId: one, type: "public-key", response: { clientDataJSON: one, authenticatorData: one, signature: one, userHandle: null } }),
    });
  });
  await page.route("**/api/admin/mfa/step-up/start", (route) => route.fulfill({ json: { flow_token: "e2e", public_key: { challenge: "AQ", rpId: "localhost" } } }));
  await page.route(new RegExp(`/api/admin/auth-security/incidents/${ID}$`), (route) => route.fulfill({ json: detail(kind) }));
  // Passkeys wie die API sie liefert (H2): laufende Nummer, Bezeichnung nur beim eigenen Passkey.
  // Der Mock merkt sich gesperrte Passkeys, damit die Liste nach «Sperren» wie im echten Ablauf neu kommt.
  const day = 86_400_000;
  const passkeys = [
    { id: "11111111-2222-4333-8444-666666666666", number: 1, label: null, created_at: new Date(Date.now() - day * 90).toISOString(), last_used_at: null, locked: true },
    { id: "11111111-2222-4333-8444-777777777777", number: 2, label: "YubiKey", created_at: new Date(Date.now() - day * 60).toISOString(), last_used_at: null, locked: false },
    { id: "11111111-2222-4333-8444-555555555555", number: 3, label: null, created_at: new Date(Date.now() - day * 30).toISOString(), last_used_at: new Date().toISOString(), locked: false },
  ];
  await page.route(new RegExp(`/api/admin/auth-security/incidents/${ID}/devices$`), (route) => route.fulfill({ json: kind === "admin"
    ? { kind: "passkey", items: passkeys, passkeys: [] }
    : { kind: "device", items: [
      { id: "aaaaaaaa-2222-4333-8444-555555555555", browser: "Firefox · Linux", country: "CH", created_at: new Date().toISOString(), last_seen_at: new Date().toISOString(), seen_in_incident: true },
      { id: "aaaaaaaa-2222-4333-8444-666666666666", browser: "Safari · iOS", country: "CH", created_at: new Date().toISOString(), last_seen_at: new Date().toISOString(), seen_in_incident: false },
    ] } }));
  await page.route(new RegExp(`/api/admin/auth-security/incidents/${ID}/(notify-tenants|revoke-device|end-admin-sessions|self-confirm)$`), (route) => {
    const original = route.request();
    const path = new URL(original.url()).pathname.split("/").pop()!;
    const body = JSON.parse(original.postData() || "{}");
    posted.push({ path, body, stepUp: Boolean(original.headers()["x-hocx-step-up"]) });
    if (path === "revoke-device") {
      const hit = passkeys.find((item) => item.id === body.device_id);
      if (hit) hit.locked = true;
    }
    return route.fulfill({ json: {} });
  });
  return posted;
}

async function shots(page: Page, name: string) {
  mkdirSync(SHOTS, { recursive: true });
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(150);
    const width = page.viewportSize()?.width ?? 1440;
    await page.screenshot({ path: `${SHOTS}/${name}-${theme}-${width}.png`, fullPage: true });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
}

test.describe("Sicherheitsbereich 1.7: Aktionen im Vorfall", () => {
  test.use({ storageState: authFiles.platformAdmin });
  test.setTimeout(240_000);

  test("Routen mit Wirkung auf Zugänge nur mit Passkey, «Das war ich» ohne (echtes Backend, 1.12)", async () => {
    const passkey = await SoftPasskey.load(passkeyFile);
    expect(passkey, "Software-Passkey aus auth.setup.ts fehlt").toBeTruthy();
    const api = await request.newContext({ baseURL, storageState: authFiles.platformAdmin, extraHTTPHeaders: { Origin: origin } });
    try {
      for (const [action, body] of [["notify-tenants", { tenant_ids: [tenantA] }], ["revoke-device", { device_id: null }], ["end-admin-sessions", {}]] as const) {
        const bare = await api.post(`/api/admin/auth-security/incidents/${ID}/${action}`, { data: body });
        expect(bare.status(), action).toBe(403);
        expect((await bare.json()).detail.code).toBe("admin_step_up_required");
      }
      // 1.12: «Das war ich» ohne Passkey - kommt bis zur fachlichen Prüfung (nicht vorhandener Vorfall: 404)
      expect((await api.post(`/api/admin/auth-security/incidents/${ID}/self-confirm`, { data: {} })).status()).toBe(404);
      // Mit gültiger Bestätigung kommt die Anfrage durch: nicht vorhandener Vorfall → 404 ohne Auskunft
      const data = JSON.stringify({ tenant_ids: [tenantA] });
      const headers = await stepUpHeaders(api, passkey!, origin, "security-incident", "POST", `/api/admin/auth-security/incidents/${ID}/notify-tenants`, data);
      const confirmed = await api.post(`/api/admin/auth-security/incidents/${ID}/notify-tenants`, { data, headers: { "Content-Type": "application/json", ...headers } });
      expect(confirmed.status()).toBe(404);
      expect((await api.get(`/api/admin/auth-security/incidents/${ID}/devices`)).status()).toBe(404);
    } finally {
      await passkey!.save(passkeyFile);
      await api.dispose();
    }
  });

  test("Netz-Vorfall: gebündelte Regeln, Mandanten informieren per Tastatur", async ({ page }) => {
    for (const [width, height] of [[1440, 1000], [390, 844]] as const) {
      await page.setViewportSize({ width, height });
      await page.unrouteAll({ behavior: "ignoreErrors" });
      const posted = await mockIncident(page, "net");
      await page.goto(`/admin/security/incidents?incident=${ID}`);
      const drawer = page.getByRole("dialog", { name: "Password Spraying aus einem Netz" });
      await expect(drawer.getByRole("heading", { name: "Gebündelte Regeln" })).toBeVisible();
      await expect(drawer.getByRole("listitem").filter({ hasText: "Viele Fehlversuche aus einem Netz" })).toBeVisible();
      await shots(page, "net-detail");
      await drawer.getByRole("tab", { name: /Verlauf/ }).click();
      await expect(drawer.getByText("Weitere Regel: Viele Fehlversuche aus einem Netz")).toBeVisible();
      const notify = drawer.getByRole("button", { name: "Mandanten informieren" });
      await notify.focus();
      await page.keyboard.press("Enter");
      // 1.12: Unteransicht im Popup statt zweitem Modal
      const modal = drawer.getByRole("region", { name: "Mandanten informieren" });
      await expect(modal.getByRole("heading", { name: "Mandanten informieren" })).toBeFocused();
      await expect(modal.getByText(/Jede Organisation sieht nur ihre eigenen Zahlen/)).toBeVisible();
      await modal.getByLabel(/Jungwacht Sursee/).check();
      await shots(page, "notify-modal");
      await modal.getByRole("button", { name: "2 Mandanten informieren" }).click();
      await expect(page.getByText("2 Mandanten informiert")).toBeVisible();
      expect(posted).toEqual([{ path: "notify-tenants", body: { tenant_ids: [tenantA, tenantB] }, stepUp: true }]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    }
  });

  test("Admin-Vorfall: Passkey sperren, Sessions beenden, «Das war ich»", async ({ page }) => {
    for (const [width, height] of [[1440, 1000], [390, 844]] as const) {
      await page.setViewportSize({ width, height });
      await page.unrouteAll({ behavior: "ignoreErrors" });
      const posted = await mockIncident(page, "admin");
      await page.goto(`/admin/security/incidents?incident=${ID}`);
      const drawer = page.getByRole("dialog", { name: "Fehlgeschlagene Admin-MFA" });
      await expect(drawer.getByRole("heading", { name: "Aktionen" })).toBeVisible();
      await shots(page, "admin-detail");

      await drawer.getByRole("button", { name: "Passkey sperren" }).click();
      const modal = drawer.getByRole("region", { name: "Passkey sperren" });
      // ohne Bezeichnung: neutrale Nummer; eigene Bezeichnung nur, wenn die API sie liefert (H2)
      const locked = modal.getByRole("row").filter({ hasText: "Passkey 1" });
      const own = modal.getByRole("row").filter({ hasText: "YubiKey" });
      const third = modal.getByRole("row").filter({ hasText: "Passkey 3" });
      // gesperrter Passkey: Kennzeichen statt Knopf («Gesperrt» exakt - der Beschreibungstext enthält «gesperrter»)
      await expect(locked.getByText("Gesperrt", { exact: true })).toBeVisible();
      await expect(locked.getByRole("button")).toHaveCount(0);
      await expect(modal.getByText(/letzte aktive Passkey/)).toHaveCount(0);
      await shots(page, "passkey-modal");
      await third.getByRole("button", { name: "Sperren" }).click();
      await page.getByRole("alertdialog").getByRole("button", { name: "Sperren" }).click();
      await expect.poll(() => posted.map((item) => item.path)).toContain("revoke-device");
      // jetzt ist nur noch einer aktiv: Hinweis, und der letzte lässt sich nicht sperren
      await expect(third.getByText("Gesperrt", { exact: true })).toBeVisible();
      await expect(modal.getByText(/letzte aktive Passkey/)).toBeVisible();
      await expect(own.getByRole("button", { name: "Sperren" })).toBeDisabled();
      await shots(page, "passkey-modal-last");
      // Escape in der Unteransicht führt zurück zum Vorfall, das Popup bleibt offen
      await page.keyboard.press("Escape");
      await expect(modal).toHaveCount(0);
      await expect(drawer).toBeVisible();

      await drawer.getByRole("button", { name: "Admin-Sessions beenden" }).click();
      await page.getByRole("alertdialog").getByRole("button", { name: "Admin-Sessions beenden" }).click();
      await drawer.getByRole("button", { name: "Das war ich" }).click();
      await page.getByRole("alertdialog").getByRole("button", { name: "Das war ich" }).click();
      await expect.poll(() => posted.map((item) => item.path)).toEqual(["revoke-device", "end-admin-sessions", "self-confirm"]);
      expect(posted[0].body).toEqual({ device_id: "11111111-2222-4333-8444-555555555555" });
      // Sperren und Sessions beenden mit Passkey, «Das war ich» seit 1.12 ohne
      expect(posted.map((item) => [item.path, item.stepUp])).toEqual([["revoke-device", true], ["end-admin-sessions", true], ["self-confirm", false]]);
    }
  });

  test("Konto-Vorfall: einzelnes Gerät oder alle widerrufen", async ({ page }) => {
    const posted = await mockIncident(page, "account");
    await page.goto(`/admin/security/incidents?incident=${ID}`);
    const drawer = page.getByRole("dialog", { name: "Konto unter Beschuss" });
    await drawer.getByRole("button", { name: "Gerät widerrufen" }).click();
    const modal = drawer.getByRole("region", { name: "Gerät widerrufen" });
    await expect(modal.getByText("Im Vorfall gesehen")).toBeVisible();
    await shots(page, "device-modal");
    await modal.getByRole("button", { name: "Widerrufen" }).first().click();
    await page.getByRole("alertdialog").getByRole("button", { name: "Widerrufen" }).click();
    await modal.getByRole("button", { name: "Alle widerrufen" }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: "Alle widerrufen" }).click();
    await expect.poll(() => posted.map((item) => item.body)).toEqual([{ device_id: "aaaaaaaa-2222-4333-8444-555555555555" }, { device_id: null }]);
  });
});
