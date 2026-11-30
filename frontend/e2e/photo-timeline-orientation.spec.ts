import { test, expect, type APIRequestContext } from "@playwright/test";
import fs from "node:fs/promises";
import path from "node:path";
import { authFiles } from "./auth";
import { uniquePng } from "./unique-fixture";

// Orientierung in der Foto-Zeitleiste (photo-timeline.tsx): Zeitstrahl rechts mit Jahreszahlen,
// per Tastatur (Pfeile = Monat, Bild auf/ab = Jahr, Pos1/Ende) und per Ziehen bedienbar, oben die
// schwebende Ortsangabe beim Scrollen. Eigene Bilder über drei Jahre, auf die gefiltert wird.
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

async function setCaptureDate(api: APIRequestContext, ids: string[], date: string) {
  const response = await api.post("/api/files/bulk-capture-date", { data: { file_ids: ids, mode: "set", corrected_date: date } });
  expect(response.ok(), await response.text()).toBeTruthy();
}

test("Zeitstrahl springt per Tastatur und Ziehen zwischen Jahren, oben steht die Ortsangabe", async ({ page, request }) => {
  test.setTimeout(240_000);
  const prefix = `orient-${Date.now()}`;
  const dates = ["2026-03-14", "2025-10-05", "2024-07-14"];
  const ids: string[] = [];
  try {
    for (const [index, date] of dates.entries()) {
      const pair = [await uploadPhoto(request, `${prefix}-${index}a.png`), await uploadPhoto(request, `${prefix}-${index}b.png`)];
      await setCaptureDate(request, pair, date);
      ids.push(...pair);
    }

    // Niedriges Fenster, damit drei Tage scrollen
    await page.setViewportSize({ width: 1280, height: 520 });
    await page.goto("/photos");
    await page.getByPlaceholder(/^Suchen nach Name, Tag/).fill(prefix);
    // Suche sortiert nach «Beste Treffer» - die Zeitleiste gibt es nur nach Datum
    // Erst wenn die Suche greift, gibt es «Neueste zuerst» als feste Wahl (vorher ist es die Automatik)
    const sort = page.getByRole("button", { name: "Sortierung: Beste Treffer" });
    await expect(sort).toBeVisible();
    await sort.click();
    await page.getByRole("menuitemradio", { name: "Neueste zuerst" }).click();
    await expect(page.locator(".photo-timeline-day")).toHaveCount(3);

    const slider = page.getByRole("slider", { name: "Zeitstrahl: zu einem Datum springen" });
    await expect(slider).toHaveAttribute("aria-valuetext", "März 2026");
    // Jahreszahlen am Rand (die am Cursor blendet sich aus, der Cursor nennt das Jahr). Die Leiste
    // bildet die Scrollhöhe ab: was im letzten Bildschirm liegt, teilt sich das untere Ende, bei nur
    // drei Tagen steht dort also nur eine der beiden älteren Jahreszahlen.
    await expect(slider.locator(".photo-timeline-year", { hasText: "2025" })).toBeVisible();
    await expect(page.locator(".photo-timeline-pill")).toHaveCount(0);

    // Tastatur: per Tab erreichbar, Bild ab = nächstes Jahr, Pfeil hoch = Monat zurück, Pos1
    await slider.focus();
    await expect(slider).toBeFocused();
    await page.keyboard.press("PageDown");
    await expect(slider).toHaveAttribute("aria-valuetext", "Oktober 2025");
    await expect(page.locator(".photo-timeline-pill")).toContainText("2025");
    await expect(page.locator(".photo-timeline-pill")).toContainText("5. Okt");
    // Die Ortsangabe ist nur Anzeige: nicht im Tab-Fluss, für Screenreader ausgeblendet
    await expect(page.locator(".photo-timeline-pill-anchor")).toHaveAttribute("aria-hidden", "true");
    await expect(page.locator(".photo-timeline-pill button, .photo-timeline-pill a")).toHaveCount(0);
    await page.keyboard.press("ArrowUp");
    await expect(slider).toHaveAttribute("aria-valuetext", "März 2026");
    await page.keyboard.press("PageDown");
    await page.keyboard.press("Home");
    await expect(slider).toHaveAttribute("aria-valuetext", "März 2026");
    // Pos1 = Anfang der Zeitleiste (unter dem Seitenkopf), nicht Seitenanfang
    const atStart = await page.evaluate(() => window.scrollY);

    // Ziehen: von oben nach unten über die Leiste -> spätere Bilder (wie mit dem Finger)
    const box = (await slider.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + 4);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 4 });
    await page.mouse.move(box.x + box.width / 2, box.y + box.height - 2, { steps: 4 });
    await page.mouse.up();
    await expect(slider).not.toHaveAttribute("aria-valuetext", "März 2026");
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(atStart + 200);
  } finally {
    if (ids.length) await request.post("/api/files/bulk-delete", { data: { file_ids: ids } }).catch(() => {});
  }
});
