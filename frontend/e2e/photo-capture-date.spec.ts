import { test, expect, type APIRequestContext } from "@playwright/test";
import fs from "node:fs/promises";
import path from "node:path";
import { authFiles } from "./auth";
import { clearPhotoSelection, filterPhotos, selectPhoto } from "./photos-page";
import { uniquePng } from "./unique-fixture";

// Korrigiertes Aufnahmedatum (Migration 0200): Mehrfachauswahl der Galerie «Aufnahmedatum» ->
// Dialog (Design 2bcd3836c55a: Termin per Tastatur suchen, Tag wählen, Uhrzeit, Live-Vorschau) ->
// POST /api/files/bulk-capture-date. Danach Einzelbearbeitung
// in der Foto-Ansicht: «Ändern › Zurücksetzen» entfernt die Korrektur wieder (zweistufige Bestätigung).
test.use({ storageState: authFiles.admin });

async function uploadPhoto(api: APIRequestContext, name: string): Promise<string> {
  const buffer = uniquePng(await fs.readFile(path.join("e2e/fixtures/photos/sample.png")));
  const response = await api.post("/api/files/gallery-uploads", { multipart: { files: { name, mimeType: "image/png", buffer } } });
  expect(response.ok(), await response.text()).toBeTruthy();
  const job = await response.json();
  await expect
    .poll(async () => (await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json()).status, { timeout: 60_000 })
    .toBe("done");
  const detail = await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json();
  return detail.imported_items[0].id as string;
}

test("Aufnahmedatum per Mehrfachauswahl korrigieren und im Viewer wiederherstellen", async ({ page, request }, testInfo) => {
  test.setTimeout(240_000);
  const stamp = Date.now();
  const name = `aufnahme-${stamp}.png`;
  // Termin für «Datum oder Termin» (Design 2bcd3836c55a): zweitägig, in der Vergangenheit, mit Beginn
  const eventTitle = `E2E Fotolager ${stamp}`;
  const createdEvent = await request.post("/api/events", { data: { event_date: "2001-06-04", event_end_date: "2001-06-05", title: eventTitle, start_time: "09:15" } });
  expect(createdEvent.ok(), await createdEvent.text()).toBeTruthy();
  const eventId = (await createdEvent.json()).id as string;
  const fileId = await uploadPhoto(request, name);
  try {
    await page.goto("/photos");
    // Gemeinsamer E2E-Mandant: auf das eigene Bild filtern (e2e/photos-page.ts, ohne Wettlauf mit dem Neuladen)
    await filterPhotos(page, name);
    const select = page.getByRole("checkbox", { name: `${name} auswählen` });
    const bulkBar = page.locator(".photo-bulk-bar");
    const dialog = page.getByRole("dialog", { name: "Aufnahmedatum ändern" });
    await expect(async () => {
      await selectPhoto(page, name);
      await bulkBar.getByRole("button", { name: "Aufnahmedatum" }).click({ timeout: 2_000 });
      await expect(dialog).toBeVisible({ timeout: 2_000 });
    }).toPass({ timeout: 60_000 });
    await expect(dialog.getByText(/^Gilt für 1 ausgewähltes Bild/)).toBeVisible();

    // Tastatur: Termin per Name suchen, Pfeil + Enter übernimmt, Tag wählen, Uhrzeit per TimeInput korrigieren
    const combo = dialog.getByRole("combobox", { name: "Datum oder Termin" });
    await combo.focus();
    await page.keyboard.type(`Fotolager ${stamp}`);
    const option = dialog.getByRole("option", { name: new RegExp(eventTitle) });
    await expect(option).toBeVisible();
    await expect(option).toContainText("2 Tage");
    for (const theme of ["light", "dark"] as const) {
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: width > 600 ? 1000 : 844 });
        await page.evaluate((value) => { document.documentElement.dataset.theme = value; }, theme);
        await page.waitForTimeout(500); // Theme-Übergang und Einblenden des Bottom-Sheets (390 px) abwarten
        await page.screenshot({ path: testInfo.outputPath(`aufnahmedatum-suche-${theme}-${width}.png`) });
      }
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("ArrowUp");
    await expect(option).toHaveAttribute("aria-selected", "true");
    await page.keyboard.press("Enter");
    await expect(combo).toHaveValue(eventTitle);
    await expect(dialog.getByRole("listbox")).toHaveCount(0);
    const time = dialog.getByLabel("Uhrzeit (optional)");
    await expect(time).toHaveValue("09:15");
    await expect(dialog.getByText("Vom Termin übernommen.")).toBeVisible();
    const secondDay = dialog.getByRole("group", { name: "Tag im Termin" }).getByRole("button").nth(1);
    await secondDay.focus();
    await page.keyboard.press("Enter");
    await expect(secondDay).toHaveAttribute("aria-pressed", "true");
    await time.focus();
    await page.keyboard.type("1430");
    await page.keyboard.press("Tab");
    await expect(time).toHaveValue("14:30");
    // Live-Vorschau des Servers
    await expect(dialog.locator(".capture-preview")).toContainText("1 Bild wird geändert.");
    await expect(dialog.locator(".capture-preview")).toContainText("05.06.2001 14:30");
    for (const theme of ["light", "dark"] as const) {
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: width > 600 ? 1000 : 844 });
        await page.evaluate((value) => { document.documentElement.dataset.theme = value; }, theme);
        await page.waitForTimeout(500); // Theme-Übergang und Einblenden des Bottom-Sheets (390 px) abwarten
        await page.screenshot({ path: testInfo.outputPath(`aufnahmedatum-vorschau-${theme}-${width}.png`) });
      }
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });

    const saved = page.waitForResponse((r) => r.url().endsWith("/api/files/bulk-capture-date") && r.request().method() === "POST");
    const apply = dialog.getByRole("button", { name: "1 Bild ändern" });
    await apply.focus();
    await page.keyboard.press("Enter");
    const response = await saved;
    expect(response.ok(), await response.text()).toBeTruthy();
    expect((await response.json()).updated_ids).toEqual([fileId]);
    await expect(page.getByText("Aufnahmedatum von 1 Bild geändert.")).toBeVisible();

    const metadata = await (await request.get(`/api/stored-files/${fileId}/metadata`)).json();
    expect(metadata.date_source).toBe("corrected");
    expect(metadata.effective_date).toBe("2001-06-05");
    expect(metadata.capture_corrected_has_time).toBe(true);

    // Einzelbearbeitung: im Viewer wieder auf das Original zurück (Datei hat kein EXIF -> Upload)
    await clearPhotoSelection(page);
    await page.locator(".photo-tile", { has: select }).locator(".photo-tile-preview").click();
    const viewer = page.getByRole("dialog", { name });
    await expect(viewer.getByText("Aufnahmedatum · Korrigiert", { exact: true })).toBeVisible();
    await expect(viewer.getByText("Das Bild hatte ursprünglich kein Aufnahmedatum.")).toBeVisible();
    // «Ändern» in der Kontextzeile öffnet den Dialog der Galerie (Design «hocX Ablage Aktionen»);
    // Zurücksetzen = Reiter «Original» mit Hinweis, danach «Rückgängig» im Toast statt Rückfrage.
    await viewer.getByRole("button", { name: "Aufnahmedatum ändern" }).click();
    const correction = page.getByRole("dialog", { name: "Aufnahmedatum ändern" });
    await correction.getByRole("tab", { name: "Original" }).click();
    await expect(correction.getByText(/^Entfernt die Korrektur\./)).toBeVisible();
    const reset = page.waitForResponse((r) => r.url().endsWith("/api/files/bulk-capture-date") && r.request().method() === "POST");
    await correction.getByRole("button", { name: "Wiederherstellen" }).click();
    const resetResponse = await reset;
    expect(resetResponse.ok()).toBeTruthy();
    expect(JSON.parse(resetResponse.request().postData() ?? "{}")).toEqual({ file_ids: [fileId], mode: "reset" });
    await expect(page.getByRole("dialog", { name: "Aufnahmedatum ändern" })).toHaveCount(0);
    await expect(viewer.getByText("Datum setzen, damit das Foto richtig einsortiert wird. Bis dahin gilt das Uploaddatum.")).toBeVisible();
    const after = await (await request.get(`/api/stored-files/${fileId}/metadata`)).json();
    expect(after.date_source).toBe("upload");
    expect(after.capture_corrected_at).toBeNull();
  } finally {
    await request.post("/api/files/bulk-delete", { data: { file_ids: [fileId] } }).catch(() => {});
    await request.delete(`/api/events/${eventId}`).catch(() => {});
  }
});
