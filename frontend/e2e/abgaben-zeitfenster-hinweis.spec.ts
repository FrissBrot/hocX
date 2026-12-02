import { test, expect, request as playwrightRequest, APIRequestContext, type Page } from "@playwright/test";
import { authFiles } from "./auth";

// 1.11: Die Abgabenliste zeigt, wenn eine offene Abgabe zurzeit nicht in der Abgabebox steht.
// Befund Prod: Termine mit Tag, Fenster 0/0, alle Termine vorbei → die Abgabebox zeigt die Abgabe
// nicht, die Verwaltung führte sie unter «Offen». Jetzt: eigene Gruppe «Zeitfenster abgelaufen»
// unten im Reiter «Offen» (zählt nicht als offen), Hinweis mit Anzahl und «Zeitfenster bearbeiten»;
// eine Abgabe, deren Fenster erst später beginnt, bleibt offen und zeigt «Öffnet am …».
// Screenshots Light/Dark bei 1440 und 390 px unter test-results/abgaben-zeitfenster/.

test.use({ storageState: authFiles.admin });

const SHOTS = "test-results/abgaben-zeitfenster";
const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
const expiredTitle = `E2E Fenster vorbei ${suffix}`;
const upcomingTitle = `E2E Fenster später ${suffix}`;

function isoInDays(days: number): string {
  return new Date(Date.now() + days * 86_400_000).toISOString().slice(0, 10);
}

function swissDate(iso: string): string {
  const [year, month, day] = iso.split("-");
  return `${day}.${month}.${year}`;
}

async function setTheme(page: Page, theme: "light" | "dark") {
  await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
  await page.waitForTimeout(400);
}

test.describe("Abgaben: Hinweis auf Zeitfenster", () => {
  let api: APIRequestContext;
  const assignmentIds: string[] = [];
  const eventIds: string[] = [];
  const upcomingDate = isoInDays(12);

  async function makeAssignment(title: string, tag: string, days: number[]) {
    for (const offset of days) {
      const event = await api.post("/api/events", { data: { event_date: isoInDays(offset), title: `E2E Anlass ${offset} ${suffix}`, tag } });
      expect(event.ok(), await event.text()).toBeTruthy();
      eventIds.push((await event.json()).id);
    }
    const assignment = await api.post("/api/submission-assignments", {
      data: {
        title,
        public_slug: `e2e-fenster-${tag}`,
        source_type: "events",
        tag_filter: tag,
        offset_days_before: 0,
        offset_days_after: 0,
        allowed_file_types: ["pdf"],
        max_files_per_element: 3,
        max_file_size_mb: 5,
        sort_order: "date",
      },
    });
    expect(assignment.ok(), await assignment.text()).toBeTruthy();
    assignmentIds.push((await assignment.json()).id);
  }

  test.beforeAll(async () => {
    api = await playwrightRequest.newContext({ baseURL: process.env.PLAYWRIGHT_BASE_URL, storageState: authFiles.admin });
    await makeAssignment(expiredTitle, `e2e-vorbei-${suffix}`, [-20, -10]);
    await makeAssignment(upcomingTitle, `e2e-spaeter-${suffix}`, [12, 30]);
  });

  test.afterAll(async () => {
    for (const id of assignmentIds) await api.delete(`/api/submission-assignments/${id}`).catch(() => {});
    for (const id of eventIds) await api.delete(`/api/events/${id}`).catch(() => {});
    await api.dispose();
  });

  test("Desktop: eigene Gruppe, Hinweis und «Zeitfenster bearbeiten» per Tastatur", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/submission-assignments", { timeout: 30_000 });
    await page.locator(".subm-list-search input").fill(suffix);

    const group = page.locator("section.subm-list-group");
    await expect(group.getByRole("heading", { name: /Zeitfenster abgelaufen/ })).toBeVisible();
    const expiredCard = group.locator("article.subm-card", { hasText: expiredTitle });
    await expect(expiredCard).toBeVisible();
    await expect(expiredCard.getByTestId("submission-box-hint")).toContainText("Zurzeit nicht in der Abgabebox");
    await expect(expiredCard.getByTestId("submission-box-hint")).toContainText("Zeitfenster abgelaufen für 2 Termine");
    await expect(expiredCard.getByTestId("submission-box-hint")).toContainText(`zuletzt bis ${swissDate(isoInDays(-10))}`);
    await expect(page.locator(".subm-list-expired-count")).toBeVisible();

    // Fenster beginnt später: bleibt in der Liste «Offen», mit Datum
    const upcomingCard = page.locator("article.subm-card", { hasText: upcomingTitle });
    await expect(upcomingCard).toBeVisible();
    await expect(group.locator("article.subm-card", { hasText: upcomingTitle })).toHaveCount(0);
    await expect(upcomingCard.getByTestId("submission-box-hint")).toContainText(`Öffnet am ${swissDate(upcomingDate)}`);

    for (const theme of ["light", "dark"] as const) {
      await setTheme(page, theme);
      await page.screenshot({ path: `${SHOTS}/abgaben-zeitfenster-1440-${theme}.png`, fullPage: true });
    }
    await setTheme(page, "light");

    // Tastatur: von der Karte per Tab auf «Zeitfenster bearbeiten», Enter öffnet das Formular
    await expiredCard.focus();
    await page.keyboard.press("Tab");
    const editButton = expiredCard.getByRole("button", { name: "Zeitfenster bearbeiten" });
    await expect(editButton).toBeFocused();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await expect(dialog.locator("input").first()).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
  });

  test("390 px: Gruppe, Hinweis-Pille und Banner im Detail", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/submission-assignments", { timeout: 30_000 });
    await page.locator(".mobile-page-list input").first().fill(suffix);

    const row = page.locator(".mobile-group .mobile-list-row", { hasText: expiredTitle });
    await expect(row).toBeVisible();
    await expect(row.getByTestId("submission-box-hint")).toContainText("Zeitfenster abgelaufen für 2 Termine");
    const upcomingRow = page.locator(".mobile-list-row", { hasText: upcomingTitle });
    await expect(upcomingRow.getByTestId("submission-box-hint")).toContainText(`Öffnet am ${swissDate(upcomingDate)}`);
    for (const theme of ["light", "dark"] as const) {
      await setTheme(page, theme);
      await page.screenshot({ path: `${SHOTS}/abgaben-zeitfenster-390-${theme}.png`, fullPage: true });
    }

    await row.click();
    const banner = page.locator(".mobile-box-hint");
    await expect(banner).toContainText("Zurzeit nicht in der Abgabebox: Zeitfenster abgelaufen für 2 Termine");
    for (const theme of ["light", "dark"] as const) {
      await setTheme(page, theme);
      await page.screenshot({ path: `${SHOTS}/abgaben-zeitfenster-390-detail-${theme}.png`, fullPage: true });
    }
    await setTheme(page, "light");
    await banner.getByRole("button", { name: "Zeitfenster bearbeiten" }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
  });
});
