import { expect, type Page } from "@playwright/test";

// Galerie /photos: auf ein eigenes Bild filtern und es auswählen - ohne Wettlauf mit dem Neuladen.
//
// Die Liste lädt nach jeder Sucheingabe verzögert neu, und jedes Neuladen leert die Auswahl. Eine
// Eingabe vor der Hydrierung setzt React beim Hydrieren wieder zurück (dann kommt nie eine gefilterte
// Anfrage). Deshalb: Eingabe wiederholen, bis die Antwort mit genau diesem Suchbegriff da ist, und
// die Auswahl prüfen statt sie anzunehmen.

export async function filterPhotos(page: Page, term: string): Promise<void> {
  const search = page.getByPlaceholder(/^Suchen nach Name, Tag/);
  await expect(async () => {
    const filtered = page.waitForResponse(
      (r) => new URL(r.url()).searchParams.get("search") === term && r.request().method() === "GET",
      { timeout: 5_000 },
    );
    await search.fill("");
    await search.fill(term);
    await filtered;
  }).toPass({ timeout: 60_000 });
  await expect(search).toHaveValue(term);
}

export async function selectPhoto(page: Page, name: string): Promise<void> {
  const select = page.getByRole("checkbox", { name: `${name} auswählen` });
  const bulkBar = page.locator(".photo-bulk-bar");
  await expect(async () => {
    if (!(await select.isChecked())) await select.click({ timeout: 2_000 });
    await expect(bulkBar).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 30_000 });
}

/** Auswahl aufheben; nach einer Änderung leert das Neuladen sie u. U. schon selbst. */
export async function clearPhotoSelection(page: Page): Promise<void> {
  const bulkBar = page.locator(".photo-bulk-bar");
  await expect(async () => {
    if (await bulkBar.count()) await page.locator(".photo-bulk-clear").click({ timeout: 2_000 });
    await expect(bulkBar).toHaveCount(0, { timeout: 2_000 });
  }).toPass({ timeout: 30_000 });
}
