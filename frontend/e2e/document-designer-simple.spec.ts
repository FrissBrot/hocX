import { test, expect } from "@playwright/test";

// Dokument-Designer, Modus «Einfach» (Designer direkt gestalten D1/D5, 1.15): Reiter Design, Inhalt und
// Seite links, Vorschau als Arbeitsfläche, Ebenen und «PDF herunterladen» in der Werkzeugleiste. Ein
// Klick in die Vorschau öffnet die Kontextleiste am Element (D2), «Mehr» den Reiter «Inhalt»; Abschnitte lassen sich
// per Tastatur (Alt+Pfeil) verschieben. Legt Screenshots ab (Light/Dark, 1440 px; Hinweis bei 390 px).

test("Einfach-Modus: Reiter, Stil, Baustein per Klick in der Vorschau, Kopfzeile «Logo mittig»", async ({ page }) => {
  test.setTimeout(300_000);
  const created = await page.request.post("/api/document-studio/examples/atlas/import", { data: { name: `E2E Einfach ${Date.now()}` } });
  expect(created.ok()).toBeTruthy();
  const template = await created.json();
  try {
    for (const theme of ["light", "dark"]) {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.goto(`/documents/templates/${template.id}`);
      await page.evaluate((value) => {
        localStorage.setItem("hocx-theme", value);
        localStorage.removeItem("hocx.documentStudio.mode");
      }, theme);
      await page.reload();
      const panel = page.getByRole("complementary", { name: "Dokument einfach gestalten" });
      await expect(panel).toBeVisible({ timeout: 60_000 });
      // Werkzeugleiste: zwei Ebenen, Status, Hauptaktion
      const levels = page.getByRole("radiogroup", { name: "Bearbeitungsmodus" });
      await expect(levels.getByRole("radio", { name: "Einfach" })).toHaveAttribute("aria-checked", "true");
      await expect(page.getByRole("button", { name: "PDF herunterladen" })).toBeVisible();
      await expect(page.getByRole("button", { name: "So übernehmen" })).toBeVisible();
      // Vorschau mit Klickflächen
      const hit = page.locator(".studio-preview-hit").first();
      await expect(hit).toBeAttached({ timeout: 90_000 });
      await page.screenshot({ path: `test-results/designer-simple-${theme}-1440.png` });

      await panel.getByRole("radio", { name: "Siegel" }).click();
      // D2: Klick auf ein Element öffnet die Kontextleiste daran (Fokus in der Leiste)
      const body = page.locator('.studio-preview-hit:not([data-hit^="master:"]):not([data-hit^="source:"]):not([aria-label="Titelseite"])').last();
      await body.click();
      const bar = page.getByRole("toolbar", { name: /^Optionen für/ });
      await expect(bar).toBeVisible();
      await expect(bar.locator("button:focus")).toHaveCount(1);
      await expect(panel.getByRole("tab", { name: "Design" })).toHaveAttribute("aria-selected", "true");
      await page.screenshot({ path: `test-results/designer-simple-bar-${theme}-1440.png` });
      // Escape schliesst, der Fokus kehrt zum Element zurück; Enter öffnet wieder
      await page.keyboard.press("Escape");
      await expect(bar).toHaveCount(0);
      await expect(body).toBeFocused();
      await page.keyboard.press("Enter");
      await expect(bar).toBeVisible();
      await bar.getByRole("button", { name: "Mehr" }).click();
      await expect(panel.getByRole("tab", { name: "Inhalt" })).toHaveAttribute("aria-selected", "true");
      await expect(panel.locator(".studio-simple-block-open")).toHaveCount(1);
      await page.screenshot({ path: `test-results/designer-simple-content-${theme}-1440.png` });
      // Logo und Kopfzeile haben eigene Klickflächen (Positionsmarken master:*)
      for (const [mark, name] of [["master:logo", "Logo"], ["master:header", "Kopfzeile"]] as const) {
        const target = page.locator(`[data-hit="${mark}"]`).first();
        if ((await target.count()) === 0) continue;
        await target.click();
        await expect(page.getByRole("toolbar", { name: `Optionen für «${name}»` })).toBeVisible();
        await page.screenshot({ path: `test-results/designer-simple-bar-${mark.slice(7)}-${theme}-1440.png` });
        await page.keyboard.press("Escape");
      }

      // Baustein-Kachel fügt nach dem gewählten Abschnitt ein; Abschnitt mit Alt+Pfeil verschieben
      const blocks = await panel.locator(".studio-simple-block").count();
      await panel.getByRole("button", { name: "«Trennlinie» einfügen" }).click();
      await expect(panel.locator(".studio-simple-block")).toHaveCount(blocks + 1);
      const names = panel.locator(".studio-simple-block-name .studio-simple-block-title");
      const firstBefore = await names.first().textContent();
      await panel.locator(".studio-simple-block-name").first().focus();
      await page.keyboard.press("Alt+ArrowDown");
      await expect(names.nth(1)).toHaveText(firstBefore ?? "");
      await page.keyboard.press("Alt+ArrowUp");
      await expect(names.first()).toHaveText(firstBefore ?? "");

      await panel.getByRole("tab", { name: "Inhalt" }).focus();
      await page.keyboard.press("ArrowDown");
      await expect(panel.getByRole("tab", { name: "Seite" })).toHaveAttribute("aria-selected", "true");
      const header = panel.getByRole("radiogroup", { name: "Kopfzeile auf jeder Seite" });
      await header.getByRole("radio", { name: "Logo mittig" }).click();
      await expect(header.getByRole("radio", { name: "Logo mittig" })).toHaveAttribute("aria-checked", "true");
      await page.screenshot({ path: `test-results/designer-simple-page-${theme}-1440.png` });
      await header.getByRole("radio", { name: "Wie im Erscheinungsbild" }).click();

      await panel.getByRole("tab", { name: "Design" }).click();
      await panel.getByRole("radiogroup", { name: "Stil" }).getByRole("radio", { name: "Wie im Profil" }).click();

      // Smartphone: das Studio bleibt dem Computer vorbehalten (Hinweis statt Arbeitsfläche)
      await page.setViewportSize({ width: 390, height: 844 });
      await page.screenshot({ path: `test-results/designer-simple-${theme}-390.png` });
    }
  } finally {
    await page.request.delete(`/api/document-templates/${template.id}`);
  }
});
