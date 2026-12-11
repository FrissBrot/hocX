import { test, expect } from "@playwright/test";

// Kopien anderer, parallel laufender Tests nie als Ausgangspunkt nehmen: eine kopierte
// Sitzungsvorlage übernimmt deren Gestaltungs-Zuweisung, die Gestaltung wäre dann geteilt.
function sourceTemplate(templates: { id: string; name: string }[]) {
  return templates.find((item) => !item.name.startsWith("E2E")) ?? templates[0];
}

// Designs (Alpin, Kreide …) im Dialog «Neue Vorlage» und Darstellung einzelner Bausteine im
// Designer einer Sitzungsvorlage. Legt Screenshots (Light/Dark) ab. Auf dem Handy zeigen
// Dokument-Studio und Vorlagen-Editor nur den Hinweis, sie am Computer zu öffnen - daher nur
// Desktop-Breite.

test("Neue Vorlage: Design-Galerie für Protokolle", async ({ page }) => {
  test.setTimeout(180_000);
  for (const theme of ["light", "dark"]) {
    for (const width of [1440]) {
      await page.setViewportSize({ width, height: 1000 });
      await page.goto("/documents");
      await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
      await page.reload();
      await page.getByRole("button", { name: "Neue Vorlage" }).click();
      const dialog = page.getByRole("dialog", { name: "Neue Vorlage" });
      // Galerie (1.15, D3): Dokumenttyp als Reiter, «Leere Vorlage» zuerst, Karten der Designs
      await expect(dialog.getByRole("tab", { name: "Protokoll", selected: true })).toBeVisible();
      const gallery = dialog.getByRole("radiogroup", { name: "Design" });
      await expect(gallery.getByRole("radio").first()).toHaveAccessibleName(/^Leere Vorlage/);
      const alpin = gallery.getByRole("radio", { name: /Protokoll Alpin/ });
      await alpin.click();
      await expect(alpin).toHaveAttribute("aria-checked", "true");
      await expect(dialog.getByRole("button", { name: "Mit Alpin starten" })).toBeEnabled();
      // Tastatur: Pfeil nach rechts wählt die nächste Karte
      await alpin.press("ArrowRight");
      await expect(alpin).toHaveAttribute("aria-checked", "false");
      await alpin.click();
      // Vorschaubilder laden lazy (die Galerie scrollt im Dialog): einmal alle ansteuern, dann
      // erst fotografieren, wenn alle da sind
      for (const image of await gallery.locator("img").all()) await image.scrollIntoViewIfNeeded();
      await expect.poll(() => dialog.locator("img").evaluateAll((images) => images.every((image) => (image as HTMLImageElement).complete && (image as HTMLImageElement).naturalWidth > 0)), { timeout: 30_000 }).toBe(true);
      await dialog.locator(".modal-content").evaluate((element) => element.scrollTo(0, 0));
      // Ohne fullPage: Chromium setzt dafür kurz andere Gerätemasse, die Seite schaltet dabei auf
      // die Mobile-Ansicht und hängt den Dialog aus (der Dialog passt ohnehin ins Fenster)
      await page.screenshot({ path: `test-results/document-designs-create-${theme}-${width}.png` });
      // Name, Kopie und Erscheinungsbild unter «Weitere Möglichkeiten»
      await dialog.getByText(/^Weitere Möglichkeiten/).click();
      await expect(dialog.getByRole("textbox", { name: "Name" })).toHaveValue("Protokoll Alpin");
      await page.screenshot({ path: `test-results/document-designs-create-more-${theme}-${width}.png` });
      await dialog.getByRole("button", { name: "Abbrechen" }).click();
      await expect(dialog).toBeHidden();
    }
  }
});

test("Designer: einen Baustein des Protokollinhalts anders darstellen", async ({ page }) => {
  test.setTimeout(240_000);
  const templates = await (await page.request.get("/api/templates")).json();
  const copy = await (await page.request.post(`/api/templates/${sourceTemplate(templates).id}/duplicate`, { data: { name: `E2E Designs ${Date.now()}` } })).json();
  try {
    const own = await page.request.post(`/api/document-studio/session-templates/${copy.id}/designs/protocol`, { data: { name: `E2E Designs ${Date.now()}` } });
    expect(own.ok()).toBeTruthy();
    for (const theme of ["light", "dark"]) {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.goto(`/templates/${copy.id}`);
      await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
      await page.reload();
      await page.getByRole("tab", { name: /^PDF/ }).click();
      // Der Designer startet im Modus «Einfach» (danach gemerkt); die Struktur gibt es in der
      // freien Gestaltung
      await expect(page.getByRole("textbox", { name: "Name der Vorlage" })).toBeVisible({ timeout: 60_000 });
      const advanced = page.getByRole("button", { name: "Erweitert öffnen" });
      if (await advanced.isVisible()) await advanced.click();
      await page.getByRole("tab", { name: "Struktur" }).click();
      const left = page.getByRole("complementary", { name: "Bausteine" });
      const blocks = left.getByRole("group", { name: "Bausteine der Sitzungsvorlage" });
      await expect(blocks).toBeVisible({ timeout: 60_000 });
      await blocks.getByRole("button").first().click();
      const panel = page.getByRole("complementary", { name: "Eigenschaften" });
      await expect(panel.getByText(/^Traktandum:/)).toBeVisible();
      await page.screenshot({ path: `test-results/document-designs-block-${theme}-1440.png` });
    }
  } finally {
    await page.request.delete(`/api/templates/${copy.id}`);
  }
});

test("Aktionsmenü einer Karte am unteren Fensterrand klappt sichtbar nach oben auf", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 700 });
  await page.goto("/documents");
  const trigger = page.getByRole("button", { name: /^Aktionen für/ }).first();
  await expect(trigger).toBeVisible({ timeout: 60_000 });
  // Karte so scrollen, dass ihr Menü-Knopf knapp über dem unteren Fensterrand steht
  await trigger.evaluate((element) => window.scrollBy(0, element.getBoundingClientRect().bottom - window.innerHeight + 24));
  await trigger.click();
  const menu = page.getByRole("menu");
  await expect(menu).toBeVisible();
  const box = await menu.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.y).toBeGreaterThanOrEqual(0);
  expect(box!.y + box!.height).toBeLessThanOrEqual(700);
  await expect(menu.getByRole("menuitem").first()).toBeInViewport();
});
