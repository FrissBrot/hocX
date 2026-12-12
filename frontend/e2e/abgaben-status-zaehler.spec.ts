import { test, expect, request as playwrightRequest, APIRequestContext, type Page } from "@playwright/test";
import { authFiles } from "./auth";

// 1.14/1.15: Die Abgabenliste zeigt je Auftrag «0 von 5 · Abgabefelder mit Einreichung» und den
// nächsten Hinweis («schliesst in …»); die Detailseite filtert nach Alle / Fehlt / Abgegeben /
// Noch nicht offen mit Zahlen (Design «hocX Abgaben neu»).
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

  test("Desktop: Zahl und Hinweis auf der Karte, Filter der Detailseite per Tastatur", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/submission-assignments", { timeout: 30_000 });
    await page.locator(".subm-list-search input").fill(suffix);

    // 1.15 (Design «Abgaben neu»): «0 von 5 · Abgabefelder mit Einreichung», «schliesst in 3 Tagen»
    const card = page.locator("article.subm-card", { hasText: title });
    await expect(card.locator(".subm-progress-count")).toHaveText("0 von 5");
    const status = card.getByTestId("submission-card-status");
    await expect(status).toContainText("Abgabefelder mit Einreichung");
    await expect(status).toContainText("Nächstes Abgabefeld schliesst in 3 Tagen");

    for (const theme of ["light", "dark"] as const) {
      await setTheme(page, theme);
      await card.screenshot({ path: `${SHOTS}/status-1440-${theme}.png` });
    }
    await setTheme(page, "light");

    // Tastatur: Titel der Karte öffnet die Detailseite (?assignment=…)
    await card.getByRole("button", { name: title, exact: true }).focus();
    await page.keyboard.press("Enter");
    const detail = page.getByTestId("submission-detail");
    await expect(detail.getByRole("heading", { name: title, level: 1 })).toBeVisible();
    await expect(page).toHaveURL(new RegExp(`assignment=${assignmentId}`));

    // Filter mit Zahlen: Fehlt = offen + überfällig, Noch nicht offen = Fenster beginnt später
    const filters = detail.getByRole("tablist", { name: "Einreichungen filtern" });
    await expect(filters.getByRole("tab", { name: /Alle\s*5/ })).toBeVisible();
    await filters.getByRole("tab", { name: /Alle/ }).focus();
    await page.keyboard.press("ArrowRight");
    await expect(filters.getByRole("tab", { name: /Fehlt\s*3/ })).toHaveAttribute("aria-selected", "true");
    await expect(detail.locator(".subm-detail-row")).toHaveCount(3);
    await expect(detail.locator(".subm-detail-row", { hasText: "Vorbei" })).toContainText("Überfällig");
    await page.screenshot({ path: `${SHOTS}/status-1440-gefiltert.png` });

    await filters.getByRole("tab", { name: /Noch nicht offen\s*2/ }).click();
    await expect(detail.locator(".subm-detail-row")).toHaveCount(2);
    await filters.getByRole("tab", { name: /Alle/ }).click();
    await expect(detail.locator(".subm-detail-row")).toHaveCount(5);

    // Zurück zur Übersicht (Knopf und Browser)
    await detail.getByRole("button", { name: /Alle Abgaben/ }).click();
    await expect(page.locator("article.subm-card", { hasText: title })).toBeVisible();
  });

  test("390 px: Zähler in der Zeile", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/submission-assignments", { timeout: 30_000 });
    await page.locator(".mobile-page-list input").first().fill(suffix);
    const row = page.locator(".mobile-list-row", { hasText: title });
    await expect(row).toContainText("0 von 5 · Abgabefelder mit Einreichung");
    await expect(row.getByTestId("submission-card-status")).toContainText("Nächstes Abgabefeld schliesst in 3 Tagen");
    for (const theme of ["light", "dark"] as const) {
      await setTheme(page, theme);
      await page.screenshot({ path: `${SHOTS}/status-390-${theme}.png`, fullPage: true });
    }
  });
});
