import { expect, type APIRequestContext, type Page, type TestInfo } from "@playwright/test";

import { isolatedTest } from "./isolated-tenant";
import { withTenantStepUp } from "./step-up";

// Zeiterfassung (1.19 P7, Briefs 72/73): «Meine Zeit» als Wochenblatt (Desktop) und Tagesrapport (390 px) gegen das
// echte Backend. Eigener Mandant mit den Features «projects» und «time_tracking» (die Demo-Organisation hat sie nicht,
// und Feature-Umschalter am geteilten Mandanten wären ein Rennen mit feature-gating.spec.ts).
const test = isolatedTest("isolated-zeit", { writer: true, features: ["projects", "time_tracking"] });

const suffix = `${Date.now()}`;
const projectTitle = `E2E Umbau ${suffix}`;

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

test.describe("Zeiterfassung: Meine Zeit", () => {
  test.use({ role: "writer" });
  let projectId = "";

  test.beforeAll(async ({ tenant }) => {
    const admin = await tenant.api("admin");
    const email = tenant.accounts.admin!.email;
    const session = await (await admin.get("/api/auth/session")).json();
    const type = await json(admin, "post", "/api/project-types", { name: `E2E Auftrag ${suffix}`, term: "order", time_enabled: true, approval_required: true });
    projectId = (await json(admin, "post", "/api/projects", { title: projectTitle, type_id: type.id, leader_id: session.user.id })).id;
    await withTenantStepUp(admin, email, () => admin.post("/api/time/activities", { data: { name: "Montage", billable_default: true } }))
      .then(async (response) => expect(response.ok(), await response.text()).toBeTruthy());
  });

  test("Wochenblatt: Zeile erfassen, per Tastatur einreichen, Freigabe sichtbar (1440)", async ({ page, tenant }, testInfo) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/time");
    await expect(page.getByRole("heading", { name: "Meine Zeit" })).toBeVisible();
    await expect(page.locator('.nav-link[href="/time"]')).toBeVisible();
    await expect(page.getByRole("heading", { name: "Diese Woche ist noch leer" })).toBeVisible();
    await shots(page, testInfo, "zeit-leer-1440");

    await page.getByRole("button", { name: "Zeile hinzufügen" }).click();
    const dialog = page.getByRole("dialog", { name: "Zeit erfassen" });
    await dialog.getByRole("button", { name: "Projekt", exact: true }).click();
    await page.getByRole("option", { name: new RegExp(projectTitle) }).click();
    await dialog.getByRole("button", { name: "Montage" }).click();
    await dialog.getByLabel(/^Dauer/).fill("1:30");
    await dialog.getByLabel("Text").fill("Wand gestellt");
    await expect(dialog.getByText("Dauer: 1.50 h (1:30)")).toBeVisible();
    await shots(page, testInfo, "zeit-dialog-1440");
    await dialog.getByRole("button", { name: "Speichern", exact: true }).click();
    await expect(dialog).toBeHidden();

    const cell = page.locator(".time-cell.time-cell-draft");
    await expect(cell).toHaveText("1.50");
    await expect(page.locator(".time-total")).toHaveText("1.50");
    await shots(page, testInfo, "zeit-woche-1440");

    // Einreichen per Tastatur
    const submit = page.getByRole("button", { name: "Woche einreichen (1 Eintrag)" });
    await submit.focus();
    await page.keyboard.press("Enter");
    await expect(page.locator(".time-cell.time-cell-submitted")).toHaveText("1.50");

    // Leitung (Admin) gibt frei - eigene Zeit könnte sie nicht freigeben (Vier-Augen)
    const admin = await tenant.api("admin");
    const entries = await (await admin.get(`/api/time/entries?project_id=${projectId}&status=submitted`)).json();
    expect(entries.items).toHaveLength(1);
    await json(admin, "post", "/api/time/entries/approve", { entry_ids: [entries.items[0].id] });
    await page.reload();
    await expect(page.locator(".time-cell.time-cell-approved")).toHaveText("1.50");
    await page.locator(".time-cell.time-cell-approved").click();
    await expect(page.getByText(/Freigegeben – der Eintrag ist unveränderlich/)).toBeVisible();
    await page.keyboard.press("Escape");
  });

  test("Tagesrapport am Handy: Schnelltaste, Karte, Projektzeit (390)", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/time");
    await expect(page.locator(".time-week-strip")).toBeVisible();
    await page.getByRole("button", { name: "Zeit erfassen" }).click();
    const sheet = page.getByRole("dialog", { name: "Zeit erfassen" });
    await sheet.getByRole("button", { name: "Projekt", exact: true }).click();
    await page.getByRole("option", { name: new RegExp(projectTitle) }).click();
    await sheet.getByRole("button", { name: "Montage" }).click();
    await sheet.getByRole("button", { name: "0:30" }).click();
    await shots(page, testInfo, "zeit-blatt-390");
    await sheet.getByRole("button", { name: "Speichern", exact: true }).click();
    await expect(sheet).toBeHidden();
    await expect(page.locator(".time-card-draft")).toContainText("0.50 h");
    await shots(page, testInfo, "zeit-tag-390");

    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(`/time/projects/${projectId}`);
    await expect(page.getByTestId("project-time-panel")).toBeVisible();
    await expect(page.getByRole("cell", { name: "Montage" }).first()).toBeVisible();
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
});
