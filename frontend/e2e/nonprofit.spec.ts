import { expect, request as playwrightRequest, test, type APIRequestContext, type Page } from "@playwright/test";

import { authFiles, platformAdminSpecPasskeyFile } from "./auth";
import { SoftPasskey, confirmedAdminPost, stepUpHeaders } from "./soft-passkey";

// hocX Nonprofit (1.13): Antrag in den Einstellungen (Tastatur) → Genehmigung im Adminportal
// (Zulassung + Verifizierung, kein Abo) → Buchung über die Abo-Verwaltung des Betreibers; API-Umgehung
// durch den Mandanten abgelehnt; Website zeigt Nonprofit-Abos getrennt mit Katalogpreisen.
// Ändert Plan und Verifizierung des Demo-Mandanten: eigenes Projekt «tenant-nonprofit» nach allen
// anderen (playwright.config.ts), räumt am Ende auf (Plan zurück, Zulassung und Verifizierung entzogen,
// Test-Pläne nicht mehr buchbar). Screenshots Light/Dark 1440/390 unter test-results/nonprofit-*.png.

test.use({ storageState: authFiles.admin });
test.describe.configure({ mode: "serial" });

const THEMES = ["light", "dark"] as const;
const WIDTHS = [1440, 390] as const;
const PLANS = [
  { code: "e2e_np_basis", name: "E2E Nonprofit", price_monthly_rp: 500, price_yearly_rp: 6000, included_user_limit: 15, gb: 25 },
  { code: "e2e_np_plus", name: "E2E Nonprofit Plus", price_monthly_rp: 1000, price_yearly_rp: 12000, included_user_limit: 50, gb: 100 },
];
const GIB = 1024 ** 3;

type AdminTenant = {
  id: string;
  name: string;
  plan_code: string | null;
  billing_cycle: "monthly" | "yearly";
  user_limit_override: number | null;
  discount_percent: number;
  billing_note: string | null;
  billing_start_date: string | null;
  contract_ends_on: string | null;
  identity_verified_at: string | null;
  nonprofit_approved_at: string | null;
};

const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;
let admin: APIRequestContext;
let passkey: SoftPasskey;
let tenantId = "";

// Verifizierung/Nonprofit bestätigen, verlängern oder entziehen nur mit Passkey (B-08, tenant-verification)
function verificationPost(path: string, data: unknown) {
  return confirmedAdminPost(admin, passkey, origin, "tenant-verification", path, data);
}
let original: AdminTenant;

async function shot(page: Page, name: string, theme: string, width: number) {
  await page.screenshot({ path: `test-results/nonprofit-${name}-${theme}-${width}.png`, fullPage: true });
}

async function adminTenant(): Promise<AdminTenant> {
  const response = await admin.get(`/api/admin/tenants/${tenantId}`);
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

function subscription(tenant: AdminTenant, planCode: string | null) {
  return {
    plan_code: planCode,
    billing_cycle: tenant.billing_cycle,
    user_limit_override: tenant.user_limit_override,
    discount_percent: tenant.discount_percent,
    billing_note: tenant.billing_note,
    billing_start_date: tenant.billing_start_date,
    contract_ends_on: tenant.contract_ends_on,
  };
}

test.beforeAll(async ({ request }) => {
  admin = await playwrightRequest.newContext({ baseURL, storageState: authFiles.platformAdmin, extraHTTPHeaders: { Origin: origin } });
  const loaded = await SoftPasskey.load(platformAdminSpecPasskeyFile("nonprofit"));
  expect(loaded, "Software-Passkey aus auth.setup.ts fehlt").toBeTruthy();
  passkey = loaded!;
  const session: { current_tenant: { id: string } } = await (await request.get("/api/auth/session")).json();
  tenantId = session.current_tenant.id;
  original = await adminTenant();
  // Sauberer Start: offener Antrag weg, Zulassung entzogen (Wiederholung nach Abbruch)
  await request.delete("/api/nonprofit/application");
  await verificationPost(`/api/admin/tenants/${tenantId}/nonprofit/revoke`, { note: "E2E-Start" });
  // Nonprofit-Pläne mit den Modulen des aktuellen Plans: der Wechsel ändert so keine Module anderer Specs
  const plans: { code: string; feature_codes: string[] }[] = await (await admin.get("/api/admin/plans")).json();
  const featureCodes = plans.find((plan) => plan.code === original.plan_code)?.feature_codes ?? [];
  for (const plan of PLANS) {
    const body = {
      name: plan.name, price_monthly_rp: plan.price_monthly_rp, price_yearly_rp: plan.price_yearly_rp, included_user_limit: plan.included_user_limit,
      included_storage_bytes: plan.gb * GIB, sort_order: 0, feature_codes: featureCodes, description: null, is_bookable: true, is_featured: false,
      load_priority: 1, nonprofit_only: true,
    };
    const exists = plans.some((row) => row.code === plan.code);
    const response = exists ? await admin.put(`/api/admin/plans/${plan.code}`, { data: body }) : await admin.post("/api/admin/plans", { data: { ...body, code: plan.code } });
    expect(response.ok(), await response.text()).toBeTruthy();
  }
});

test.afterAll(async () => {
  if (!admin) return;
  const current = await adminTenant();
  await admin.patch(`/api/admin/tenants/${tenantId}/subscription`, { data: subscription(current, original.plan_code) });
  await verificationPost(`/api/admin/tenants/${tenantId}/nonprofit/revoke`, { note: "E2E-Ende" });
  if (!original.identity_verified_at) await verificationPost(`/api/admin/tenants/${tenantId}/identity-verification/revoke`, {});
  const plans: Record<string, unknown>[] = await (await admin.get("/api/admin/plans")).json();
  for (const plan of plans.filter((row) => PLANS.some((own) => own.code === row.code))) {
    await admin.put(`/api/admin/plans/${plan.code}`, { data: { ...plan, is_bookable: false } });
  }
  await admin.dispose();
});

test("Website zeigt Nonprofit-Abos getrennt mit Katalogpreisen (Light/Dark, 1440/390, Tastatur)", async ({ browser }) => {
  test.setTimeout(180_000);
  for (const theme of THEMES) {
    for (const width of WIDTHS) {
      const context = await browser.newContext({ colorScheme: theme, viewport: { width, height: width > 640 ? 900 : 844 } });
      const page = await context.newPage();
      try {
        await page.goto("/website/nonprofit");
        const plans = page.locator("#abos");
        await expect(plans.getByRole("heading", { name: "E2E Nonprofit", exact: true })).toBeVisible({ timeout: 60_000 });
        await expect(plans.getByRole("heading", { name: "E2E Nonprofit Plus" })).toBeVisible();
        await expect(plans.getByText("CHF 60.–")).toBeVisible();
        await expect(plans.getByText("CHF 120.–")).toBeVisible();
        await expect(plans.getByText("Bis 50 Benutzer")).toBeVisible();
        await expect(page.getByText(/MISSING_MESSAGE/)).toHaveCount(0);
        await shot(page, "website", theme, width);
        if (theme === "light" && width === 1440) {
          // Startseite: Nonprofit-Abos nicht bei den kommerziellen Preisen, Hinweis führt zur Seite
          await page.goto("/website");
          const pricing = page.locator("#preise");
          await expect(pricing.getByRole("heading", { name: "E2E Nonprofit", exact: true })).toHaveCount(0);
          const teaser = pricing.getByRole("link", { name: "Zu den Nonprofit-Abos" });
          await teaser.focus();
          await page.keyboard.press("Enter");
          await expect(page).toHaveURL(/\/website\/nonprofit#abos$/);
        }
      } finally {
        await context.close();
      }
    }
  }
});

test("Antrag per Tastatur, keine Umgehung über die API", async ({ page, request }) => {
  test.setTimeout(180_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/tenant-settings/abo?tab=nonprofit");
  // 1.14: Der Antrag öffnet im Popup (Entwurf wird dabei automatisch gespeichert)
  const open = page.getByRole("button", { name: "Antrag stellen" });
  await expect(open).toBeVisible({ timeout: 60_000 });
  await open.focus();
  await page.keyboard.press("Enter");
  const submit = page.getByRole("dialog").getByRole("button", { name: "Antrag einreichen" });
  await expect(submit).toBeVisible();
  await expect(submit).toBeDisabled();
  for (const theme of THEMES) {
    for (const width of WIDTHS) {
      await page.emulateMedia({ colorScheme: theme });
      await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
      await expect(page.getByRole("heading", { name: "Nonprofit-Status beantragen" })).toBeVisible();
      await shot(page, "antrag", theme, width);
    }
  }
  await page.emulateMedia({ colorScheme: "light" });
  await page.setViewportSize({ width: 1440, height: 900 });

  await page.getByLabel(/^Zweck der Organisation/).focus();
  await page.keyboard.type("Turnen und Spiel für Kinder im Dorf");
  await page.keyboard.press("Tab");
  await page.keyboard.type("Wöchentliche offene Trainings, Sommerlager");
  await page.getByLabel("Kinder und Jugend").focus();
  await page.keyboard.press("Space");
  await page.getByLabel(/^Kontaktperson/).focus();
  await page.keyboard.type("Anna Beispiel");
  await page.keyboard.press("Tab");
  await page.keyboard.type("Präsidentin");
  await page.getByLabel(/^Wir arbeiten nicht gewinnorientiert/).focus();
  await page.keyboard.press("Space");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Space");
  await expect(submit).toBeEnabled();
  await submit.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByText("In Prüfung").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Antrag zurückziehen" })).toBeVisible();

  // Kein zweiter offener Antrag, keine Buchung oder Zulassung über Mandanten- oder Admin-API
  const again = await request.post("/api/nonprofit/application", {
    data: { legal_form: "association", purpose: "x", contribution: "y", areas: [], contact_name: "A", contact_role: "B", confirms_no_profit: true, confirms_volunteer_led: true },
  });
  expect(again.status()).toBe(409);
  expect((await request.patch(`/api/admin/tenants/${tenantId}/subscription`, { data: subscription(original, PLANS[0].code) })).ok()).toBeFalsy();
  expect((await request.post(`/api/admin/tenants/${tenantId}/nonprofit/approve`, { data: { expected_name: original.name } })).ok()).toBeFalsy();
  // Auch der Betreiber kann vor der Genehmigung nicht buchen
  const early = await admin.patch(`/api/admin/tenants/${tenantId}/subscription`, { data: subscription(original, PLANS[0].code) });
  expect(early.status()).toBe(400);
  expect((await early.json()).detail).toBe("nonprofit_plan_not_allowed");
});

test("Genehmigung im Adminportal: Zulassung + Verifizierung, keine Buchung; danach beide Abos buchbar", async ({ browser, page }) => {
  test.setTimeout(180_000);
  const context = await browser.newContext({ storageState: authFiles.platformAdmin, viewport: { width: 1440, height: 900 } });
  const adminPage = await context.newPage();
  // Genehmigen verlangt eine Passkey-Bestätigung (B-08): die Browser-Abfrage wird simuliert, die
  // Anfrage selbst bekommt eine echte, an Methode/Pfad/Body gebundene Bestätigung des Software-Passkeys.
  await adminPage.addInitScript(() => {
    const one = new Uint8Array([1]).buffer;
    Object.defineProperty(navigator.credentials, "get", {
      configurable: true,
      value: async () => ({ id: "AQ", rawId: one, type: "public-key", response: { clientDataJSON: one, authenticatorData: one, signature: one, userHandle: null } }),
    });
  });
  await adminPage.route("**/api/admin/mfa/step-up/start", (route) => route.fulfill({ json: { flow_token: "e2e", public_key: { challenge: "AQ", rpId: "localhost" } } }));
  await adminPage.route(/\/api\/admin\/tenants\/[^/]+\/nonprofit\/(approve|revoke|extend)$/, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const confirm = await stepUpHeaders(admin, passkey, origin, "tenant-verification", request.method(), path, request.postData() ?? "");
    const headers = Object.fromEntries(Object.entries(request.headers()).filter(([name]) => name.toLowerCase() !== "x-hocx-step-up"));
    await route.continue({ headers: { ...headers, ...confirm } });
  });
  try {
    await adminPage.goto("/admin/nonprofit");
    const row = adminPage.getByRole("row").filter({ hasText: original.name });
    await expect(row).toBeVisible({ timeout: 60_000 });
    for (const theme of THEMES) {
      await adminPage.emulateMedia({ colorScheme: theme });
      await adminPage.screenshot({ path: `test-results/nonprofit-admin-${theme}-1440.png`, fullPage: true });
    }
    await adminPage.emulateMedia({ colorScheme: "light" });
    const review = row.getByRole("button", { name: "Prüfen" });
    await review.focus();
    await adminPage.keyboard.press("Enter");
    const dialog = adminPage.getByRole("dialog");
    await expect(dialog.getByText("Turnen und Spiel für Kinder im Dorf")).toBeVisible();
    await dialog.getByRole("button", { name: "Genehmigen" }).click();
    await expect(adminPage.getByText(/ist als Nonprofit zugelassen/)).toBeVisible({ timeout: 30_000 });
  } finally {
    await context.close();
  }

  const approved = await adminTenant();
  expect(approved.nonprofit_approved_at).not.toBeNull();
  expect(approved.identity_verified_at).not.toBeNull();
  expect(approved.plan_code).toBe(original.plan_code);

  for (const plan of PLANS) {
    const booked = await admin.patch(`/api/admin/tenants/${tenantId}/subscription`, { data: subscription(approved, plan.code) });
    expect(booked.ok(), await booked.text()).toBeTruthy();
    expect((await booked.json()).plan_code).toBe(plan.code);
  }

  for (const theme of THEMES) {
    for (const width of WIDTHS) {
      await page.emulateMedia({ colorScheme: theme });
      await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
      await page.goto("/tenant-settings/abo?tab=nonprofit");
      await expect(page.getByText("Genehmigt").first()).toBeVisible({ timeout: 60_000 });
      await expect(page.getByText("Euer Abo")).toBeVisible();
      await shot(page, "genehmigt", theme, width);
    }
  }
});

test("Bestätigung alle 2 Jahre: Angaben per Tastatur bestätigen, Adminportal nimmt sie zur Kenntnis", async ({ browser, page }) => {
  test.setTimeout(180_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/tenant-settings/abo?tab=nonprofit");
  await expect(page.getByText("Gültig bis")).toBeVisible({ timeout: 60_000 });
  // Vor Fälligkeit: Formular über «Angaben aktualisieren» (Tastatur) im Popup öffnen
  const toggle = page.getByRole("button", { name: "Angaben aktualisieren" });
  await toggle.focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  // Vorbelegt mit dem genehmigten Antrag
  await expect(dialog.getByLabel(/^Zweck der Organisation/)).toHaveValue("Turnen und Spiel für Kinder im Dorf");
  const submit = dialog.getByRole("button", { name: "Angaben bestätigen" });
  await expect(submit).toBeDisabled();
  // Desktop und Smartphone rendern eigene Ansichten: nach einem Wechsel das Popup wieder öffnen
  const ensureOpen = async () => {
    if (!(await dialog.isVisible())) {
      await toggle.focus();
      await page.keyboard.press("Enter");
    }
    await expect(submit).toBeVisible();
  };
  for (const theme of THEMES) {
    for (const width of WIDTHS) {
      await page.emulateMedia({ colorScheme: theme });
      await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
      await ensureOpen();
      await shot(page, "bestaetigung", theme, width);
    }
  }
  await page.emulateMedia({ colorScheme: "light" });
  await page.setViewportSize({ width: 1440, height: 900 });
  await ensureOpen();
  await page.getByLabel(/^Funktion/).focus();
  await page.keyboard.press("End");
  await page.keyboard.type(" (seit 2026)");
  await page.getByRole("checkbox", { name: /nicht gewinnorientiert/ }).focus();
  await page.keyboard.press("Space");
  await page.getByRole("checkbox", { name: /überwiegend ehrenamtlich/ }).focus();
  await page.keyboard.press("Space");
  await expect(submit).toBeEnabled();
  await submit.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByText(/zwei Jahre bestätigt/)).toBeVisible({ timeout: 30_000 });
  // Nach dem Bestätigen zurück im Normalzustand (Popup zu, Angaben wieder aktualisierbar)
  await expect(page.getByRole("button", { name: "Angaben aktualisieren" })).toBeVisible({ timeout: 30_000 });

  const context = await browser.newContext({ storageState: authFiles.platformAdmin, viewport: { width: 1440, height: 900 } });
  const adminPage = await context.newPage();
  try {
    await adminPage.goto("/admin/nonprofit");
    const row = adminPage.getByRole("row").filter({ hasText: original.name }).filter({ hasText: "Bestätigung" });
    await expect(row).toBeVisible({ timeout: 60_000 });
    await expect(row.getByText("Angaben geändert")).toBeVisible();
    for (const theme of THEMES) {
      await adminPage.emulateMedia({ colorScheme: theme });
      await adminPage.screenshot({ path: `test-results/nonprofit-admin-bestaetigung-${theme}-1440.png`, fullPage: true });
    }
    await adminPage.emulateMedia({ colorScheme: "light" });
    const acknowledge = row.getByRole("button", { name: "Zur Kenntnis genommen" });
    await acknowledge.focus();
    await adminPage.keyboard.press("Enter");
    await expect(adminPage.getByText(/zur Kenntnis genommen\./)).toBeVisible({ timeout: 30_000 });
    await expect(adminPage.getByRole("row").filter({ hasText: original.name }).filter({ hasText: "Bestätigung" })).toHaveCount(0);
  } finally {
    await context.close();
  }
});

test("Nach Ablauf: Bestätigung als Antrag auf Verlängerung (Tastatur, Light/Dark, 1440/390)", async ({ page }) => {
  // Ablauf lässt sich im E2E-Stack nicht herbeiführen (keine DB-Zeitreise): der echte Stand wird
  // abgefangen und als abgelaufen ausgeliefert; die Bestätigung geht nicht an den Server. Das
  // Backend-Verhalten (keine Verlängerung, Antrag, Entscheid im Adminportal) prüft
  // backend/tests/test_nonprofit_lifecycle.py.
  test.setTimeout(120_000);
  let renewalAt: string | null = null;
  let posted = 0;
  await page.route("**/api/nonprofit", async (route) => {
    const response = await route.fetch();
    const state = await response.json();
    // Entwurf ausblenden: Eingaben im Test legen serverseitig einen an, der Stand hier ist nachgestellt
    await route.fulfill({
      response,
      json: { ...state, draft: null, expires_at: "2026-12-01T10:00:00Z", confirm_due: true, expired: true, renewal_requested_at: renewalAt },
    });
  });
  await page.route("**/api/nonprofit/confirmation", async (route) => {
    posted += 1;
    renewalAt = "2026-12-05T10:00:00Z";
    const current = await page.request.get("/api/nonprofit");
    const state = await current.json();
    await route.fulfill({ json: { ...state, draft: null, expires_at: "2026-12-01T10:00:00Z", confirm_due: true, expired: true, renewal_requested_at: renewalAt } });
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/tenant-settings/abo?tab=nonprofit");
  const open = page.getByRole("button", { name: "Verlängerung beantragen" });
  await expect(open).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/hocX prüft sie und verlängert die Zulassung/)).toBeVisible();
  await open.focus();
  await page.keyboard.press("Enter");
  const submit = page.getByRole("dialog").getByRole("button", { name: "Verlängerung beantragen" });
  await expect(submit).toBeVisible();
  for (const theme of THEMES) {
    for (const width of WIDTHS) {
      await page.emulateMedia({ colorScheme: theme });
      await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
      await expect(submit).toBeVisible({ timeout: 30_000 });
      await shot(page, "verlaengerung", theme, width);
    }
  }
  await page.emulateMedia({ colorScheme: "light" });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.getByRole("checkbox", { name: /nicht gewinnorientiert/ }).focus();
  await page.keyboard.press("Space");
  await page.getByRole("checkbox", { name: /überwiegend ehrenamtlich/ }).focus();
  await page.keyboard.press("Space");
  await expect(submit).toBeEnabled();
  await submit.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByText(/prüft euren Antrag auf Verlängerung/)).toBeVisible({ timeout: 30_000 });
  expect(posted).toBe(1);
  await expect(page.getByText(/Die Verlängerung ist beantragt/)).toBeVisible();
  await expect(submit).toHaveCount(0);
  for (const theme of THEMES) {
    for (const width of WIDTHS) {
      await page.emulateMedia({ colorScheme: theme });
      await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
      // Smartphone rendert eine eigene Ansicht und lädt den Stand neu
      await expect(page.getByText(/Die Verlängerung ist beantragt/)).toBeVisible({ timeout: 30_000 });
      await shot(page, "verlaengerung-beantragt", theme, width);
    }
  }
  await page.emulateMedia({ colorScheme: "light" });
  await page.setViewportSize({ width: 1440, height: 900 });
  const update = page.getByRole("button", { name: "Antrag aktualisieren" });
  await update.focus();
  await page.keyboard.press("Enter");
  await expect(submit).toBeVisible();
});
