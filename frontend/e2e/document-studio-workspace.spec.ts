import { test, expect } from "@playwright/test";

// Document Studio P1 «Layout-Gerüst» (Design 45feb388e3e2): App-Navigation als erzwungene Schiene,
// senkrechte Reiter, Leisten einklappbar (Fokus), Zoomleiste, rechte Leiste mit Pfad und Fussaktionen.
// Screenshots Light/Dark bei 1440, 1280 (Laptop: startet im Fokus) und 1024 px.
// P2: Leistenzustand pro Person im Backend, Menü ⋯ per Tastatur, «PDF herunterladen» aus der Vorschau.

test("Document Studio: Leisten einklappen, Reiter per Tastatur, Fokus am Laptop", async ({ page }) => {
  test.setTimeout(300_000);
  const created = await page.request.post("/api/document-studio/examples/atlas/import", { data: { name: `E2E Arbeitsfläche ${Date.now()}` } });
  expect(created.ok()).toBeTruthy();
  const template = await created.json();
  // Startzustand je Breite ohne gespeicherte persönliche Einstellung prüfen (die Person kann sie aus
  // einem früheren Lauf schon haben)
  await page.route("**/api/users/me/ui-preferences", (route) => route.fulfill({ json: { values: {} } }));
  try {
    for (const theme of ["light", "dark"]) {
      for (const width of [1440, 1280, 1024]) {
        await page.setViewportSize({ width, height: 900 });
        await page.goto(`/documents/templates/${template.id}`);
        await page.evaluate((value) => {
          localStorage.setItem("hocx-theme", value);
          localStorage.setItem("hocx.documentStudio.mode", "advanced");
          localStorage.removeItem("hocx.documentStudio.panels");
        }, theme);
        await page.reload();
        // Schiene steht schon vor der Hydrierung (Inline-Skript im Root-Layout)
        expect(await page.evaluate(() => document.documentElement.dataset.navRail)).toBe("1");
        await expect(page.getByRole("main", { name: "Arbeitsfläche" })).toBeVisible({ timeout: 60_000 });
        const leftToggle = page.getByRole("button", { name: "Linke Seitenleiste", exact: true });
        // Ab 1300 px und schmaler: Fokus (beide Leisten eingeklappt), sonst beide offen
        await expect(leftToggle).toHaveAttribute("aria-pressed", width > 1300 ? "true" : "false");
        await page.screenshot({ path: `test-results/studio-workspace-${theme}-${width}.png` });
      }
    }

    await page.unroute("**/api/users/me/ui-preferences");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`/documents/templates/${template.id}`);
    await expect(page.getByRole("main", { name: "Arbeitsfläche" })).toBeVisible({ timeout: 60_000 });
    // Senkrechte Reiter: Pfeil ab wechselt zu «Struktur»
    await page.getByRole("tab", { name: "Elemente" }).focus();
    await page.keyboard.press("ArrowDown");
    await expect(page.getByRole("tab", { name: "Struktur" })).toHaveAttribute("aria-selected", "true");
    await expect(page.getByRole("tabpanel").getByRole("list", { name: "Legende" })).toBeVisible();
    await page.screenshot({ path: "test-results/studio-workspace-structure-dark-1440.png" });
    // Fokus per Tastatur: beide Leisten-Schalter der Werkzeugleiste
    await page.getByRole("button", { name: "Linke Seitenleiste", exact: true }).press("Enter");
    await page.getByRole("button", { name: "Rechte Seitenleiste", exact: true }).press("Enter");
    await expect(page.getByRole("tabpanel")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Rechte Seitenleiste ausklappen" })).toBeVisible();
    await page.screenshot({ path: "test-results/studio-workspace-focus-dark-1440.png" });
    // Pro Person für alle Vorlagen gemerkt (Backend): auch ohne den Wert im Browser weiter im Fokus
    await expect
      .poll(async () => (await (await page.request.get("/api/users/me/ui-preferences")).json()).values["document_studio.panels"], { timeout: 10_000 })
      .toEqual({ left: false, right: false });
    await page.evaluate(() => localStorage.removeItem("hocx.documentStudio.panels"));
    await page.reload();
    await expect(page.getByRole("button", { name: "Rechte Seitenleiste ausklappen" })).toBeVisible({ timeout: 60_000 });
    // Zoomleiste
    const zoom = page.getByRole("group", { name: "Ansicht der Seite" });
    await zoom.getByRole("button", { name: "Vergrössern" }).click();
    await expect(zoom.getByRole("button", { name: "An Breite anpassen" })).toBeVisible();

    // Menü ⋯ per Tastatur: öffnen, «Tastenkürzel (?)» wählen, mit Escape schliessen
    await page.getByRole("button", { name: "Weitere Aktionen" }).press("Enter");
    const menu = page.getByRole("menu", { name: "Weitere Aktionen" });
    await expect(menu.getByRole("menuitem", { name: "Revisionen …" })).toBeVisible();
    await page.screenshot({ path: "test-results/studio-menu-1440.png" });
    await menu.getByRole("menuitem", { name: "Tastenkürzel (?)" }).press("Enter");
    const help = page.getByRole("dialog", { name: "Tastenkürzel" });
    await expect(help).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(help).toHaveCount(0);

    // Vorschau: «PDF herunterladen» mit Beispieldaten
    await page.getByRole("radio", { name: "Vorschau", exact: true }).click();
    const download = page.waitForEvent("download", { timeout: 120_000 });
    await page.getByRole("button", { name: "PDF herunterladen" }).click();
    expect((await download).suggestedFilename()).toMatch(/\.pdf$/);
    await expect(page.getByRole("region", { name: "Fehler und Hinweise" })).toBeVisible();
    await page.screenshot({ path: "test-results/studio-preview-issues-1440.png" });
  } finally {
    await page.request.delete(`/api/document-templates/${template.id}`);
  }
});
