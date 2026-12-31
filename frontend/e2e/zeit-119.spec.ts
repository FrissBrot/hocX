import { expect, request as playwrightRequest, test, type APIRequestContext, type Page, type TestInfo } from "@playwright/test";

import { locales } from "../i18n/locale-config.generated";
import { loadNamespace } from "../i18n/load-messages";
import { authFiles } from "./auth";
import { withTenantStepUp } from "./step-up";

// Zeiterfassung (1.19 P7, Briefs 72/73/75/76): «Meine Zeit» als Wochenblatt (Desktop) und Tagesrapport (390 px),
// Freigabe durch die Projektleitung, Einstellungen › Zeit - gegen das echte Backend im Demo-Mandanten. Die Features
// «projects» und «time_tracking» schaltet die Spec selbst ein und stellt danach den vorigen Stand wieder her (Muster
// assistant-import-119.spec.ts). Bewusst kein eigener Mandant: jede isolierte Spec verbraucht Passkey-Bestätigungen
// des Plattform-Admins (Budget je Shard, soft-passkey.ts). Namen mit Zeitstempel, damit sich nichts überschneidet.

test.describe.configure({ mode: "serial" });
test.use({ storageState: authFiles.writer });

const suffix = `${Date.now()}`;
const projectTitle = `E2E Umbau ${suffix}`;
const activityName = `Montage ${suffix}`;
const FEATURES = ["projects", "time_tracking"];

// Die Demo-Konten können eine andere UI-Sprache gewählt haben (andere Specs stellen sie um): Texte deshalb
// aus dem Katalog in allen Sprachen, wo möglich über data-help-id.
/* eslint-disable @typescript-eslint/no-explicit-any */
const catalogs = locales.map((locale) => loadNamespace(`messages/${locale}`, "time") as any);
function escape(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
function pick(path: string): string[] {
  return catalogs.map((catalog) => path.split(".").reduce((node, key) => node?.[key], catalog) as string);
}
/** Text aus dem Katalog «time» in jeder Sprache, exakt. */
function any(path: string): RegExp {
  return new RegExp(`^(${pick(path).map(escape).join("|")})$`);
}
/** Teil eines Textes (Anfang bis zum ersten Platzhalter) in jeder Sprache. */
function anyStart(path: string): RegExp {
  return new RegExp(`(${pick(path).map((text) => escape(text.split("{")[0].trim())).join("|")})`);
}
const helpId = (page: Page, id: string) => page.locator(`[data-help-id="${id}"]`);

async function json(api: APIRequestContext, method: "post" | "put", path: string, data: unknown) {
  const response = await api[method](path, { data });
  expect(response.ok(), `${method.toUpperCase()} ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

async function shots(page: Page, testInfo: TestInfo, name: string) {
  await page.screenshot({ path: testInfo.outputPath(`${name}.png`) });
  await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
  await page.screenshot({ path: testInfo.outputPath(`${name}-dark.png`) });
  await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
}

function localDay(offset = 0): string {
  const date = new Date(Date.now() + offset * 86_400_000);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

test.describe("Zeiterfassung", () => {
  let platform: APIRequestContext;
  let admin: APIRequestContext;
  let writer: APIRequestContext;
  let tenantId = "";
  let featuresBefore: string[] = [];
  let projectId = "";
  let activityId = "";

  test.beforeAll(async () => {
    const baseURL = process.env.PLAYWRIGHT_BASE_URL;
    platform = await playwrightRequest.newContext({ baseURL, storageState: authFiles.platformAdmin });
    admin = await playwrightRequest.newContext({ baseURL, storageState: authFiles.admin });
    writer = await playwrightRequest.newContext({ baseURL, storageState: authFiles.writer });
    const session = await (await admin.get("/api/auth/session")).json();
    tenantId = session.current_tenant.id;
    featuresBefore = session.current_tenant.enabled_features;
    const missing = FEATURES.filter((code) => !featuresBefore.includes(code));
    if (missing.length > 0) {
      const response = await platform.put(`/api/admin/tenants/${tenantId}/features`, { data: { enabled_codes: [...featuresBefore, ...missing] } });
      expect(response.ok(), await response.text()).toBeTruthy();
    }
    const type = await json(admin, "post", "/api/project-types", { name: `E2E Auftrag ${suffix}`, term: "order", time_enabled: true, approval_required: true });
    projectId = (await json(admin, "post", "/api/projects", { title: projectTitle, type_id: type.id, leader_id: session.user.id })).id;
    const created = await withTenantStepUp(admin, session.user.email, () => admin.post("/api/time/activities", { data: { name: activityName, billable_default: true } }));
    expect(created.ok(), await created.text()).toBeTruthy();
    activityId = (await created.json()).id;
  });

  test.afterAll(async () => {
    if (featuresBefore.length > 0 && FEATURES.some((code) => !featuresBefore.includes(code))) {
      await platform.put(`/api/admin/tenants/${tenantId}/features`, { data: { enabled_codes: featuresBefore } }).catch(() => undefined);
    }
    await Promise.all([platform?.dispose(), admin?.dispose(), writer?.dispose()]);
  });

  test("Wochenblatt: Zeile erfassen, per Tastatur einreichen, Freigabe sichtbar (1440)", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/time");
    await expect(page.getByRole("heading", { name: any("pageTitle"), level: 1 })).toBeVisible();
    await expect(page.locator('.nav-link[href="/time"]')).toBeVisible();
    await shots(page, testInfo, "zeit-woche-vorher-1440");

    await helpId(page, "time.week.add_row").click();
    const dialog = page.getByRole("dialog", { name: any("entry.createTitle") });
    await dialog.getByRole("button", { name: any("entry.project") }).click();
    await page.getByRole("option", { name: new RegExp(projectTitle) }).click();
    await dialog.getByRole("button", { name: activityName }).click();
    await dialog.getByRole("textbox", { name: anyStart("entry.duration") }).first().fill("1:30");
    await dialog.getByRole("textbox", { name: any("entry.description") }).fill("Wand gestellt");
    await expect(dialog.getByText(/1\.50 h \(1:30\)/)).toBeVisible();
    await shots(page, testInfo, "zeit-dialog-1440");
    await dialog.locator('[data-help-id="time.entry.save"]').click();
    await expect(dialog).toBeHidden();

    const cell = (status: string) => page.getByRole("button", { name: new RegExp(`${projectTitle} ${activityName}.*1\\.50 h, (${pick(`status.${status}`).map(escape).join("|")})`) });
    // Zellen ohne überflüssige Nullen (Mockup «Zeit Wochenblatt»), Summen mit zwei Stellen
    await expect(cell("draft")).toHaveText("1.5");
    await shots(page, testInfo, "zeit-woche-1440");

    // Einreichen per Tastatur
    const submit = helpId(page, "time.week.submit");
    await submit.focus();
    await page.keyboard.press("Enter");
    await expect(cell("submitted")).toBeVisible();

    // Leitung (Admin) gibt frei - die eigene Zeit könnte sie nicht freigeben (Vier-Augen)
    const entries = await (await admin.get(`/api/time/entries?project_id=${projectId}&status=submitted`)).json();
    expect(entries.items).toHaveLength(1);
    await json(admin, "post", "/api/time/entries/approve", { entry_ids: [entries.items[0].id] });
    await page.reload();
    await cell("approved").click();
    await expect(page.getByText(any("entry.readOnly.approved"))).toBeVisible();
    await page.keyboard.press("Escape");
  });

  test("Tagesrapport am Handy: Schnelltaste, Karte, Zeit des Projekts (390)", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/time");
    await expect(page.locator(".time-week-strip")).toBeVisible();
    await page.locator(".mobile-fab").click();
    const sheet = page.getByRole("dialog", { name: any("entry.createTitle") });
    // Zuletzt benutzte Projekte stehen am Handy als Auswahl oben (Mockup «Zeit Tagesrapport»), sonst die Suche
    const recent = sheet.getByRole("radio", { name: new RegExp(projectTitle) });
    if (await recent.count()) {
      await recent.check();
    } else {
      await sheet.getByRole("button", { name: any("entry.project") }).click();
      await page.getByRole("option", { name: new RegExp(projectTitle) }).click();
    }
    await sheet.getByRole("button", { name: activityName }).click();
    await sheet.getByRole("button", { name: "0:30" }).click();
    await shots(page, testInfo, "zeit-blatt-390");
    await sheet.locator('[data-help-id="time.entry.save"]').click();
    await expect(sheet).toBeHidden();
    await expect(page.locator(".time-card-draft").filter({ hasText: projectTitle })).toContainText("0.50 h");
    await shots(page, testInfo, "zeit-tag-390");

    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(`/time/projects/${projectId}`);
    await expect(page.getByTestId("project-time-panel")).toBeVisible();
    await expect(page.getByRole("cell", { name: activityName }).first()).toBeVisible();
    await shots(page, testInfo, "zeit-projekt-1440");
  });

  test("Freigaben: zurückweisen mit Grund, freigeben; Einstellungen › Zeit (1440)", async ({ browser }, testInfo) => {
    const day = localDay(-1);
    const ids: string[] = [];
    for (const minutes of [60, 45]) {
      ids.push((await json(writer, "post", "/api/time/entries", { project_id: projectId, activity_id: activityId, work_date: day, minutes, description: `E2E ${suffix} ${minutes}` })).id);
    }
    await json(writer, "post", "/api/time/entries/submit", { entry_ids: ids });

    const context = await browser.newContext({ storageState: authFiles.admin, viewport: { width: 1440, height: 1000 } });
    const page = await context.newPage();
    await page.goto(`/time/approvals?project=${projectId}`);
    await expect(page.getByRole("heading", { name: any("approvals.title"), level: 1 })).toBeVisible();
    await expect(helpId(page, "time.approvals.approve_all")).toContainText("2");
    await shots(page, testInfo, "zeit-freigaben-1440");

    // Zeilenaktionen im Menü «Weitere Aktionen» (Mockup «Zeit Freigaben»)
    await page.locator(".time-approval-row").filter({ hasText: `E2E ${suffix} 45` }).locator("[aria-haspopup='menu']").click();
    await page.getByRole("menuitem", { name: any("approvals.reject") }).click();
    const reason = page.getByRole("dialog").filter({ has: page.getByRole("textbox") });
    await reason.getByRole("textbox").fill("Bitte Tätigkeit präzisieren");
    await reason.getByRole("button", { name: any("approvals.reject") }).click();
    await expect(page.locator(".time-approval-row")).toHaveCount(1);
    await helpId(page, "time.approvals.approve_all").click();
    await expect(page.getByRole("heading", { name: any("approvals.allDoneTitle") })).toBeVisible();

    const rejected = await (await writer.get(`/api/time/entries/${ids[1]}`)).json();
    expect(rejected.status).toBe("rejected");
    expect(rejected.reject_reason).toBe("Bitte Tätigkeit präzisieren");

    await page.goto("/time/reports");
    await expect(page.getByRole("heading", { name: any("reports.title"), level: 1 })).toBeVisible();
    await expect(helpId(page, "time.reports.timesheet")).toBeVisible();
    await shots(page, testInfo, "zeit-auswertung-1440");

    await page.goto("/tenant-settings/time");
    await expect(page.getByRole("heading", { name: any("settings.activities") })).toBeVisible();
    await expect(page.getByRole("button", { name: activityName, exact: true })).toBeVisible();
    await expect(page.getByRole("radio", { name: any("settings.quarter") })).toBeChecked();
    await shots(page, testInfo, "zeit-einstellungen-1440");
    await context.close();
  });
});

