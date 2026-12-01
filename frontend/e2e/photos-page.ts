import { expect, type Page } from "@playwright/test";

// Galerie /photos: auf ein eigenes Bild filtern und es auswählen - ohne Wettlauf mit dem Neuladen.
//
// Die Liste lädt nach jeder Sucheingabe verzögert neu, und jedes Neuladen leert die Auswahl. Eine
// Eingabe vor der Hydrierung setzt React beim Hydrieren wieder zurück (dann kommt nie eine gefilterte
// Anfrage). Deshalb: Eingabe wiederholen, bis die Antwort mit genau diesem Suchbegriff da ist, und
// die Auswahl prüfen statt sie anzunehmen.

// Nur die Liste selbst (GET /api/files?…&search=…) zählt - die Zählung über /api/files/timeline trägt
// denselben Suchbegriff und kam teils vor dem Neuladen der Liste an (Auswahl danach wieder geleert).
function isFilteredList(url: string, term: string): boolean {
  const parsed = new URL(url);
  return parsed.pathname === "/api/files" && parsed.searchParams.get("search") === term;
}

export async function filterPhotos(page: Page, term: string): Promise<void> {
  const search = page.getByPlaceholder(/^Suchen nach Name, Tag/);
  let attempt = 0;
  await expect(async () => {
    const filtered = page.waitForResponse((r) => r.request().method() === "GET" && isFilteredList(r.url(), term), { timeout: 5_000 });
    if (attempt++ > 0) {
      // Erneuter Versuch: erst leeren und die Entprellung (250 ms) abwarten, sonst bleibt der
      // Suchbegriff unverändert und es gibt keine neue Anfrage.
      await search.fill("");
      await page.waitForTimeout(400);
    }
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
