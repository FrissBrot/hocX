import { test, expect, request as playwrightRequest, APIRequestContext } from "@playwright/test";
import { authFiles } from "./auth";

// Abgaben-Übersicht nach Design «Abgaben v4» (1.4.1): Karten statt Tabelle, Reiter mit
// Unterstrich, im Detail Filter (Alle/Abgegeben/Ausstehend), Kachelraster und das einzelne
// Element im selben Popup mit Zurück-Link.

test.use({ storageState: authFiles.admin });

const suffix = `${Date.now()}`;
const title = `E2E Übersicht ${suffix}`;

test.describe("Abgaben-Übersicht", () => {
  let api: APIRequestContext;
  let assignmentId: string | undefined;
  const eventIds: string[] = [];

  test.beforeAll(async () => {
    api = await playwrightRequest.newContext({ baseURL: process.env.PLAYWRIGHT_BASE_URL, storageState: authFiles.admin });
    const tag = `e2e-uebersicht-${suffix}`;
    for (const offset of [0, 7]) {
      const date = new Date(Date.now() + offset * 86_400_000).toISOString().slice(0, 10);
      const event = await api.post("/api/events", { data: { event_date: date, title: `E2E Höck ${offset} ${suffix}`, tag } });
      expect(event.ok(), await event.text()).toBeTruthy();
      eventIds.push((await event.json()).id);
    }
    const assignment = await api.post("/api/submission-assignments", {
      data: {
        title,
        public_slug: `e2e-uebersicht-${suffix}`,
        source_type: "events",
        tag_filter: tag,
        offset_days_before: 30,
        offset_days_after: 30,
        allowed_file_types: ["pdf"],
        max_files_per_element: 3,
        max_file_size_mb: 5,
        sort_order: "date",
      },
    });
    expect(assignment.ok(), await assignment.text()).toBeTruthy();
    assignmentId = (await assignment.json()).id;
  });

  test.afterAll(async () => {
    if (assignmentId) await api.delete(`/api/submission-assignments/${assignmentId}`).catch(() => {});
    for (const id of eventIds) await api.delete(`/api/events/${id}`).catch(() => {});
    await api.dispose();
  });

  test("Karten, Reiter und Detailseite mit Filter, Tabelle und Abgabefeld", async ({ page }, testInfo) => {
    await page.goto("/submission-assignments", { timeout: 30_000 });
    await expect(page.getByRole("tab", { name: /Laufend/ })).toHaveAttribute("aria-selected", "true");
    const card = page.locator("article.subm-card", { hasText: title });
    await expect(card).toBeVisible();
    await expect(card.locator(".subm-progress-count")).toHaveText("0 von 2");
    await expect(card).toContainText("Anlässe mit Einreichung");
    // Bearbeiten und Löschen stehen im Aktionsmenü
    await card.getByRole("button", { name: `Weitere Aktionen zu «${title}»` }).click();
    await expect(page.getByRole("menuitem", { name: "Bearbeiten" })).toBeVisible();
    await expect(page.getByRole("menuitem", { name: "Löschen" })).toBeVisible();
    await page.keyboard.press("Escape");
    await page.screenshot({ path: testInfo.outputPath("abgaben-liste.png"), fullPage: true });
    await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
    await page.screenshot({ path: testInfo.outputPath("abgaben-liste-dark.png"), fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.screenshot({ path: testInfo.outputPath("abgaben-liste-390-dark.png"), fullPage: true });
    await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
    await page.screenshot({ path: testInfo.outputPath("abgaben-liste-390.png"), fullPage: true });
    await page.setViewportSize({ width: 1440, height: 1000 });
    // Desktop-Ansicht wieder aufgebaut (der Wechsel mountet die Seite neu)
    await expect(card).toBeVisible();

    await card.getByRole("button", { name: `Öffnen: ${title}` }).click();
    const detail = page.getByTestId("submission-detail");
    await expect(detail.getByRole("heading", { name: title, level: 1 })).toBeVisible();
    await expect(detail.getByRole("tab", { name: /Einreichungen\s*2/ })).toHaveAttribute("aria-selected", "true");
    const filters = detail.getByRole("tablist", { name: "Einreichungen filtern" });
    await expect(filters.getByRole("tab", { name: /Alle\s*2/ })).toBeVisible();
    await expect(detail.locator(".subm-detail-row")).toHaveCount(2);
    await filters.getByRole("tab", { name: /Abgegeben\s*0/ }).click();
    await expect(detail.locator(".subm-detail-row")).toHaveCount(0);
    await filters.getByRole("tab", { name: /Alle\s*2/ }).click();
    await expect(detail.getByRole("columnheader", { name: "Anlass" })).toBeVisible();
    await expect(detail.locator(".subm-detail-row")).toHaveCount(2);
    await page.screenshot({ path: testInfo.outputPath("abgaben-detail.png"), fullPage: true });
    await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
    await page.screenshot({ path: testInfo.outputPath("abgaben-detail-dark.png"), fullPage: true });
    await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });

    // Smartphone: dieselbe Abgabe (gleiche Adresse) in der mobilen Ansicht
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.locator(".mobile-page-list").getByText(title).first()).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath("abgaben-detail-390.png"), fullPage: true });
    await page.setViewportSize({ width: 1440, height: 1000 });
    await expect(page.getByTestId("submission-detail").locator(".subm-detail-row")).toHaveCount(2);

    // Weitere Reiter
    await detail.getByRole("tab", { name: "Einstellungen" }).click();
    await expect(detail.getByRole("button", { name: "Einstellungen bearbeiten" })).toBeVisible();
    await detail.getByRole("tab", { name: "Verlauf" }).click();
    await expect(detail.locator(".table-empty")).toContainText("Keine Einträge");
    await detail.getByRole("tab", { name: /Einreichungen/ }).click();

    // Abgabefeld als Dialog
    await detail.locator(".subm-detail-row .subm-element-open").first().click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByText("Dateien", { exact: true })).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath("abgaben-element.png") });
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);

    // Zurück im Browser führt zur Übersicht
    await page.goBack();
    await expect(page.locator("article.subm-card", { hasText: title })).toBeVisible();
  });
});
