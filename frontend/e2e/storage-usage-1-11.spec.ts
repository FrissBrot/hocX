import { test, expect, type Locator, type Page } from "@playwright/test";
import { authFiles } from "./auth";
import { createIsolatedTenant, isolatedAuthFile, type IsolatedTenant } from "./isolated-tenant";

// Speicher (1.11): Vereinsseite Abo & Nutzung › Speicher und Adminportal › Speicher-Übersicht.
// Tastatur: Reiter mit Pfeiltaste wechseln, Filter «Über 80 %» mit Pfeiltaste wählen, Papierkorb per
// Enter öffnen und mit Escape schliessen. Screenshots hell/dunkel, 1440/390 nach test-results/storage-usage-shots.
const SHOTS = "test-results/storage-usage-shots";

// Eigener Mandant (isolated-tenant.ts) für die Vereinsseite: Plan, Kontingent und Dateien des
// Demo-Mandanten ändern andere Specs (storage-quota, storage-packages, Uploads).
const SPEC = "isolated-storage-usage";
let tenant: IsolatedTenant;
test.beforeAll(async () => {
  test.setTimeout(180_000);
  tenant = await createIsolatedTenant(SPEC);
});
test.afterAll(async () => {
  await tenant?.dispose();
});

// Wartet auf die Antwort eines Endpunkts (Status 200) statt auf eine feste Zeit
const apiOk = (page: Page, pathname: string) =>
  page.waitForResponse((response) => new URL(response.url()).pathname === pathname && response.request().method() === "GET" && response.status() === 200);

async function shot(page: Page, name: string, ready?: Locator, fullPage = true) {
  // Keine seitliche Scrollleiste (390 px): Inhalt darf nicht breiter als das Fenster sein
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()?.width ?? 0);
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    if (ready) await expect(ready).toBeVisible();
    await page.waitForTimeout(150);
    await page.screenshot({ path: `${SHOTS}/${name}-${page.viewportSize()?.width}-${theme}.png`, fullPage });
  }
}

test.describe("Abo & Nutzung › Speicher", () => {
  test.use({ storageState: isolatedAuthFile(SPEC, "admin") });

  test("Reiter per Tastatur, Aufteilung, Verlauf, Abspielkopien und Papierkorb", async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width: 1440, height: 900 });
    const first = await page.goto("/tenant-settings/abo");
    expect(first?.status(), "Seite /tenant-settings/abo").toBe(200);
    const overviewTab = page.getByRole("tab", { name: "Abo & Nutzung" });
    await expect(overviewTab).toBeVisible();
    await expect(page.getByRole("button", { name: "Details →" })).toBeVisible();
    await shot(page, "abo-uebersicht");

    // Tastatur: Fokus auf den aktiven Reiter, Pfeil rechts aktiviert «Speicher»
    await overviewTab.focus();
    await page.keyboard.press("ArrowRight");
    await expect(page).toHaveURL(/tab=storage/);
    await expect(page.getByRole("tab", { name: "Speicher" })).toHaveAttribute("aria-selected", "true");
    await expect(page.getByRole("heading", { name: "Wofür der Platz gebraucht wird" })).toBeVisible();
    await expect(page.getByRole("table", { name: "Speicher nach Kategorie" })).toBeVisible();
    await expect(page.getByText("Verlauf · 12 Monate")).toBeVisible();
    await expect(page.getByRole("switch", { name: /Abspielkopien speichern/ })).toBeVisible();

    // Papierkorb per Tastatur öffnen und schliessen
    const trash = page.getByRole("button", { name: "Papierkorb öffnen" });
    await trash.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("dialog")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(trash).toBeFocused();

    await page.waitForLoadState("networkidle");
    await shot(page, "abo-speicher");
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/tenant-settings/abo?tab=storage");
    await page.waitForLoadState("networkidle");
    await shot(page, "abo-speicher");
  });
});

test.describe("Abo & Nutzung › Speicher mit Beispieldaten", () => {
  test.use({ storageState: isolatedAuthFile(SPEC, "admin") });

  // Nur Darstellung: der E2E-Verein hat keine Dateien, darum liefern die beiden Lese-Endpunkte hier
  // Beispielwerte (Verlauf mit Sprung im Sommer und dessen Ursache). Backend-Logik: pytest.
  test("Diagramm, Prognose und Satz zum Sprung", async ({ page }) => {
    const GB = 1024 ** 3;
    const now = new Date();
    const months = Array.from({ length: 12 }, (_, index) => {
      const date = new Date(now.getFullYear(), now.getMonth() - 11 + index, 1);
      return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`;
    });
    const values = [32.4, 33.1, 34.0, 35.2, 36.0, 38.9, 44.6, 46.3, 48.1, 50.2, 52.0, 53.9];
    await page.route("**/api/storage/usage", (route) =>
      route.fulfill({
        json: {
          total_bytes: 53.9 * GB,
          quota_bytes: 100 * GB,
          categories: [
            { key: "photos", label: "Fotos", bytes: 41.2 * GB },
            { key: "videos", label: "Videos", bytes: 6.1 * GB },
            { key: "video_copies", label: "Video-Kopien", bytes: 1.8 * GB },
            { key: "files", label: "Dateien", bytes: 3.4 * GB },
            { key: "protocols", label: "Protokolle", bytes: 0.42 * GB },
            { key: "trash", label: "Papierkorb", bytes: 0.92 * GB },
            { key: "other", label: "Sonstiges", bytes: 0.06 * GB },
          ],
        },
      }),
    );
    await page.route("**/api/storage/history", (route) =>
      route.fulfill({
        json: {
          points: months.map((month, index) => ({ month, bytes: Math.round(values[index] * GB) })),
          collecting_since: `${months[0]}-01`,
          rate_bytes_per_month: Math.round(3.2 * GB),
          months_left: 14.4,
          quota_bytes: 100 * GB,
          jump: { month: months[6], growth_bytes: Math.round(5.7 * GB), kind: "event", bytes: Math.round(4.9 * GB), title: "Sommerlager" },
        },
      }),
    );
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      // Erst die (gemockten) Antworten abwarten, dann prüfen: der Server-Render der Seite braucht auf dem Runner länger als 5 s
      const history = apiOk(page, "/api/storage/history");
      const navigation = await page.goto("/tenant-settings/abo?tab=storage");
      expect(navigation?.status(), "Seite /tenant-settings/abo").toBe(200);
      await history;
      await expect(page.getByText(/kommt vor allem von Fotos zum Termin «Sommerlager»/)).toBeVisible();
      await page.waitForLoadState("networkidle");
      await shot(page, "abo-speicher-daten");
      if (width === 1440) {
        // Hohes Fenster statt fullPage: das Vergrössern beim fullPage-Screenshot baut die Ansicht neu auf
        await page.setViewportSize({ width: 1440, height: 1900 });
        await page.goto("/tenant-settings/abo");
        await expect(page.getByRole("list", { name: "Grösste Kategorien" })).toBeVisible();
        await page.waitForLoadState("networkidle");
        await shot(page, "abo-uebersicht-daten", page.getByRole("list", { name: "Grösste Kategorien" }), false);
      }
    }
  });
});

test.describe("Adminportal › Speicher-Übersicht", () => {
  test.use({ storageState: authFiles.platformAdmin });

  test("Kennzahlen, Verlauf, Filter per Tastatur", async ({ page }) => {
    test.setTimeout(120_000);
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      const portal = await page.goto("/admin/storage-usage");
      expect(portal?.status(), "Seite /admin/storage-usage (Server-Render)").toBe(200);
      await expect(page.getByRole("heading", { name: "Speicher-Übersicht", level: 1 })).toBeVisible();
      await expect(page.getByRole("region", { name: "Kennzahlen Speicher" })).toBeVisible();
      await page.waitForLoadState("networkidle");
      await shot(page, "admin-speicher");
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    const all = page.getByRole("tab", { name: /^Alle/ });
    await all.focus();
    await page.keyboard.press("ArrowRight");
    await expect(page).toHaveURL(/filter=over80/);
    await expect(page.getByRole("tab", { name: /Über 80 %/ })).toHaveAttribute("aria-selected", "true");
  });
});
