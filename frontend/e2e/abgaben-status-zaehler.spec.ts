import { test, expect, request as playwrightRequest, APIRequestContext, type Page } from "@playwright/test";
import { authFiles } from "./auth";

// 1.14: Die Abgabenliste zeigt je Auftrag unter dem Fortschritt, wie viele Elemente gerade offen,
// überfällig und noch nicht eröffnet sind (nur nicht eingereichte). Ein Klick auf einen Chip öffnet
// den Auftrag mit der Elementliste auf diesen Zustand gefiltert. Mobil reine Anzeige.
// Screenshots Light/Dark bei 1440 und 390 px unter test-results/abgaben-status-zaehler/.

test.use({ storageState: authFiles.admin });

const SHOTS = "test-results/abgaben-status-zaehler";
const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
const title = `E2E Status ${suffix}`;

// Datum in Schweizer Zeit wie das Backend (local_today)
function isoInDays(days: number): string {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Zurich" }).format(new Date());
  const date = new Date(`${today}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

function dayMonth(iso: string): string {
  const [, month, day] = iso.split("-");
  return `${day}.${month}.`;
}

async function setTheme(page: Page, theme: "light" | "dark") {
  await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
  await page.waitForTimeout(400);
}

test.describe("Abgaben: offen, überfällig, öffnet später", () => {
  let api: APIRequestContext;
  let assignmentId: string | undefined;
  let linkId: string | undefined;

  test.beforeAll(async () => {
    api = await playwrightRequest.newContext({ baseURL: process.env.PLAYWRIGHT_BASE_URL, storageState: authFiles.admin });
    const link = await api.post("/api/submission-links", { data: { name: `E2E Status ${suffix}`, unlimited: true } });
    expect(link.ok(), await link.text()).toBeTruthy();
    linkId = (await link.json()).id;
    const assignment = await api.post("/api/submission-assignments", {
      data: {
        title,
        public_slug: `e2e-status-${suffix}`,
        source_type: "manual",
        allowed_file_types: ["pdf"],
        max_files_per_element: 3,
        max_file_size_mb: 5,
        sort_order: "date",
        link_ids: [linkId],
        manual_elements: [
          { name: "Ohne Fenster" },
          { name: "Läuft", window_start: isoInDays(-2), window_end: isoInDays(3) },
          { name: "Vorbei", window_end: isoInDays(-3) },
          { name: "Später A", window_start: isoInDays(5) },
          { name: "Später B", window_start: isoInDays(9) },
        ],
      },
    });
    expect(assignment.ok(), await assignment.text()).toBeTruthy();
    assignmentId = (await assignment.json()).id;
  });

  test.afterAll(async () => {
    if (assignmentId) await api.delete(`/api/submission-assignments/${assignmentId}`).catch(() => {});
    if (linkId) await api.delete(`/api/submission-links/${linkId}`).catch(() => {});
    await api.dispose();
  });

  test("Desktop: Chips unter dem Fortschritt, Tastatur filtert die Elementliste", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/submission-assignments", { timeout: 30_000 });
    await page.locator(".subm-list-search input").fill(suffix);

    const card = page.locator("article.subm-card", { hasText: title });
    const chips = card.getByTestId("submission-outstanding");
    await expect(chips).toBeVisible();
    await expect(chips).toContainText("2 offen");
    await expect(chips).toContainText("1 überfällig");
    await expect(chips).toContainText(`2 öffnen später (ab ${dayMonth(isoInDays(5))})`);
    const overdue = chips.getByRole("button", { name: /1 Element ist überfällig/ });
    await expect(overdue).toHaveAttribute("title", "1 Element ist überfällig: Zeitfenster abgelaufen, nicht eingereicht");

    for (const theme of ["light", "dark"] as const) {
      await setTheme(page, theme);
      await card.screenshot({ path: `${SHOTS}/status-1440-${theme}.png` });
    }
    await setTheme(page, "light");

    // Tastatur: Karte → erster Chip → zweiter Chip, Enter filtert auf «Überfällig»
    await card.focus();
    await page.keyboard.press("Tab");
    await expect(chips.getByRole("button", { name: /2 Elemente sind offen/ })).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(overdue).toBeFocused();
    await page.keyboard.press("Enter");
    const activeFilter = page.locator(".subm-detail .filter-tabs-option-active");
    await expect(activeFilter).toContainText("Überfällig");
    await expect(page.locator(".subm-element-card")).toHaveCount(1);
    await expect(page.locator(".subm-element-card")).toContainText("Vorbei");
    await page.screenshot({ path: `${SHOTS}/status-1440-gefiltert.png` });

    // Andere Filter: «Öffnet später» zeigt zwei, «Alle» fünf
    await page.locator(".subm-detail .filter-tabs-option", { hasText: "Öffnet später" }).click();
    await expect(page.locator(".subm-element-card")).toHaveCount(2);
    await page.locator(".subm-detail .filter-tabs-option", { hasText: "Alle" }).click();
    await expect(page.locator(".subm-element-card")).toHaveCount(5);
  });

  test("390 px: Zähler in der Zeile", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/submission-assignments", { timeout: 30_000 });
    await page.locator(".mobile-page-list input").first().fill(suffix);
    const row = page.locator(".mobile-list-row", { hasText: title });
    const chips = row.getByTestId("submission-outstanding");
    await expect(chips).toContainText("2 offen");
    await expect(chips).toContainText("1 überfällig");
    await expect(chips).toContainText(`2 öffnen später (ab ${dayMonth(isoInDays(5))})`);
    await expect(chips.getByRole("button")).toHaveCount(0);
    for (const theme of ["light", "dark"] as const) {
      await setTheme(page, theme);
      await page.screenshot({ path: `${SHOTS}/status-390-${theme}.png`, fullPage: true });
    }
  });
});
