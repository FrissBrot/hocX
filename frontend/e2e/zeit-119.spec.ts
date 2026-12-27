import { expect, request as playwrightRequest, test, type APIRequestContext, type Page, type TestInfo } from "@playwright/test";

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
    await expect(page.getByRole("heading", { name: "Meine Zeit", level: 1 })).toBeVisible();
    await expect(page.locator('.nav-link[href="/time"]')).toBeVisible();
    await shots(page, testInfo, "zeit-woche-vorher-1440");

    await page.getByRole("button", { name: "Zeile hinzufügen" }).click();
    const dialog = page.getByRole("dialog", { name: "Zeit erfassen" });
    await dialog.getByRole("button", { name: "Projekt", exact: true }).click();
    await page.getByRole("option", { name: new RegExp(projectTitle) }).click();
    await dialog.getByRole("button", { name: activityName }).click();
    await dialog.getByLabel(/^Dauer/).fill("1:30");
    await dialog.getByLabel("Text").fill("Wand gestellt");
    await expect(dialog.getByText("Dauer: 1.50 h (1:30)")).toBeVisible();
    await shots(page, testInfo, "zeit-dialog-1440");
    await dialog.getByRole("button", { name: "Speichern", exact: true }).click();
    await expect(dialog).toBeHidden();

    const cell = (status: string) => page.getByRole("button", { name: new RegExp(`${projectTitle} ${activityName}.*1\\.50 h, ${status}`) });
    await expect(cell("Entwurf")).toHaveText("1.50");
    await shots(page, testInfo, "zeit-woche-1440");

    // Einreichen per Tastatur
    const submit = page.getByRole("button", { name: /^Woche einreichen \(\d+ Eint/ });
    await submit.focus();
    await page.keyboard.press("Enter");
    await expect(cell("Eingereicht")).toBeVisible();

    // Leitung (Admin) gibt frei - die eigene Zeit könnte sie nicht freigeben (Vier-Augen)
    const entries = await (await admin.get(`/api/time/entries?project_id=${projectId}&status=submitted`)).json();
    expect(entries.items).toHaveLength(1);
    expect(entries.items[0].can_decide).toBe(true);
    await json(admin, "post", "/api/time/entries/approve", { entry_ids: [entries.items[0].id] });
    await page.reload();
    await cell("Freigegeben").click();
    await expect(page.getByText(/Freigegeben – der Eintrag ist unveränderlich/)).toBeVisible();
    await page.keyboard.press("Escape");
  });

  test("Tagesrapport am Handy: Schnelltaste, Karte, Zeit des Projekts (390)", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/time");
    await expect(page.locator(".time-week-strip")).toBeVisible();
    await page.getByRole("button", { name: "Zeit erfassen" }).click();
    const sheet = page.getByRole("dialog", { name: "Zeit erfassen" });
    await sheet.getByRole("button", { name: "Projekt", exact: true }).click();
    await page.getByRole("option", { name: new RegExp(projectTitle) }).click();
    await sheet.getByRole("button", { name: activityName }).click();
    await sheet.getByRole("button", { name: "0:30" }).click();
    await shots(page, testInfo, "zeit-blatt-390");
    await sheet.getByRole("button", { name: "Speichern", exact: true }).click();
    await expect(sheet).toBeHidden();
    await expect(page.locator(".time-card-draft").filter({ hasText: projectTitle })).toContainText("0.50 h");
    await shots(page, testInfo, "zeit-tag-390");

    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(`/time/projects/${projectId}`);
    await expect(page.getByTestId("project-time-panel")).toBeVisible();
    await expect(page.getByRole("cell", { name: activityName }).first()).toBeVisible();
    await shots(page, testInfo, "zeit-projekt-1440");
  });

  test("Freigaben: zurückweisen mit Grund, freigeben; Einstellungen › Zeit (1440)", async ({ browser, tenant }, testInfo) => {
    const writer = await tenant.api("writer");
    const activities = await (await writer.get("/api/time/activities")).json();
    const yesterday = new Date(Date.now() - 86_400_000);
    const day = `${yesterday.getFullYear()}-${String(yesterday.getMonth() + 1).padStart(2, "0")}-${String(yesterday.getDate()).padStart(2, "0")}`;
    const ids: string[] = [];
    for (const minutes of [60, 45]) {
      ids.push((await json(writer, "post", "/api/time/entries", { project_id: projectId, activity_id: activities[0].id, work_date: day, minutes, description: `E2E ${minutes}` })).id);
    }
    await json(writer, "post", "/api/time/entries/submit", { entry_ids: ids });

    const context = await tenant.newContext(browser, "admin");
    const page = await context.newPage();
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/time/approvals");
    await expect(page.getByRole("heading", { name: "Freigaben", level: 1 })).toBeVisible();
    await expect(page.getByRole("button", { name: "Alle freigeben (2)" })).toBeVisible();
    await shots(page, testInfo, "zeit-freigaben-1440");

    const rows = page.locator(".time-approval-row");
    await rows.filter({ hasText: "E2E 45" }).getByRole("button", { name: "Zurückweisen" }).click();
    const reason = page.getByRole("dialog", { name: "Eintrag zurückweisen" });
    await reason.getByRole("textbox").fill("Bitte Tätigkeit präzisieren");
    await reason.getByRole("button", { name: "Zurückweisen" }).click();
    await expect(page.getByText("1 Eintrag zurückgewiesen.")).toBeVisible();
    await page.getByRole("button", { name: "Freigeben (1)" }).click();
    await expect(page.getByRole("heading", { name: "Alles freigegeben" })).toBeVisible();

    const rejected = await (await writer.get(`/api/time/entries/${ids[1]}`)).json();
    expect(rejected.status).toBe("rejected");
    expect(rejected.reject_reason).toBe("Bitte Tätigkeit präzisieren");

    await page.goto("/tenant-settings/time");
    await expect(page.getByRole("heading", { name: "Tätigkeiten" })).toBeVisible();
    await page.getByRole("button", { name: "Neue Tätigkeit" }).click();
    const create = page.getByRole("dialog", { name: "Neue Tätigkeit" });
    await create.getByLabel("Name").fill(`Planung ${suffix}`);
    await create.getByLabel(/Satz je Stunde/).fill("140");
    await create.getByRole("button", { name: "Speichern" }).click();
    await expect(page.getByRole("button", { name: `Planung ${suffix}` })).toBeVisible();
    await expect(page.getByRole("cell", { name: "CHF 140.00" })).toBeVisible();
    await shots(page, testInfo, "zeit-einstellungen-1440");
    await context.close();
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
    await expect(page.getByRole("heading", { name: "Freigaben", level: 1 })).toBeVisible();
    await expect(page.getByRole("button", { name: "Alle freigeben (2)" })).toBeVisible();
    await shots(page, testInfo, "zeit-freigaben-1440");

    await page.locator(".time-approval-row").filter({ hasText: `E2E ${suffix} 45` }).getByRole("button", { name: "Zurückweisen" }).click();
    const reason = page.getByRole("dialog", { name: "Eintrag zurückweisen" });
    await reason.getByRole("textbox").fill("Bitte Tätigkeit präzisieren");
    await reason.getByRole("button", { name: "Zurückweisen" }).click();
    await expect(page.getByText("1 Eintrag zurückgewiesen.")).toBeVisible();
    await page.getByRole("button", { name: "Freigeben (1)" }).click();
    await expect(page.getByRole("heading", { name: "Alles freigegeben" })).toBeVisible();

    const rejected = await (await writer.get(`/api/time/entries/${ids[1]}`)).json();
    expect(rejected.status).toBe("rejected");
    expect(rejected.reject_reason).toBe("Bitte Tätigkeit präzisieren");

    await page.goto("/time/reports");
    await expect(page.getByRole("heading", { name: "Auswertung", level: 1 })).toBeVisible();
    await expect(page.getByRole("button", { name: "Stundennachweis" })).toBeVisible();
    await shots(page, testInfo, "zeit-auswertung-1440");

    await page.goto("/tenant-settings/time");
    await expect(page.getByRole("heading", { name: "Tätigkeiten" })).toBeVisible();
    await expect(page.getByRole("button", { name: activityName })).toBeVisible();
    await expect(page.getByRole("radio", { name: "Viertelstunde" })).toBeChecked();
    await shots(page, testInfo, "zeit-einstellungen-1440");
    await context.close();
  });
});

