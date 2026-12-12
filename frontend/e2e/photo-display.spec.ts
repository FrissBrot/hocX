import { test, expect, type APIRequestContext, type Page, type Request } from "@playwright/test";
import fs from "node:fs/promises";
import path from "node:path";
import { authFiles } from "./auth";
import { pngWithGps, uniquePng } from "./unique-fixture";

// Ansichtsstufe (1.12): Der Foto-Viewer lädt nach der Vorschau die Ansicht (/display, srcset 1280/2048)
// statt des Originals, blättert mit ←/→ (Nachbarn vorgeladen) und lädt das Original erst per
// «Original laden». Belegbilder hell/dunkel bei 1440 und 390 px.
test.use({ storageState: authFiles.admin });

async function uploadPng(api: APIRequestContext, name: string, gps = false): Promise<string> {
  let buffer = uniquePng(await fs.readFile(path.join("e2e/fixtures/photos/sample.png")));
  if (gps) buffer = pngWithGps(buffer, 46.5101, 7.7716);
  const response = await api.post("/api/files/gallery-uploads", { multipart: { files: { name, mimeType: "image/png", buffer } } });
  expect(response.ok(), await response.text()).toBeTruthy();
  const job = await response.json();
  await expect
    .poll(async () => (await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json()).status, { timeout: 60_000 })
    .toBe("done");
  const detail = await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json();
  return detail.imported_items[0].id as string;
}

async function searchOwnPhotos(page: Page, stem: string, count: number) {
  const search = page.getByPlaceholder(/^Suchen nach Name, Tag/);
  await expect(async () => {
    await search.fill(stem);
    await expect(search).toHaveValue(stem);
    await expect(page.locator(".photo-tile")).toHaveCount(count, { timeout: 10_000 });
    await expect(search).toHaveValue(stem);
  }).toPass({ timeout: 90_000 });
}

test("Foto-Ansicht lädt die Ansichtsstufe statt des Originals, blättert mit ←/→ und lädt das Original auf Wunsch", async ({ page, request }) => {
  test.setTimeout(300_000);
  // Zufälliger Stamm ohne Zeitstempel: die Suche ist unscharf, ähnliche Stämme paralleler Specs träfen sonst mit.
  const stem = `pvstufe${Math.random().toString(36).slice(2, 10)}`;
  const names = [`${stem}-a.png`, `${stem}-b.png`, `${stem}-c.png`];
  const ids = [await uploadPng(request, names[0], true), await uploadPng(request, names[1]), await uploadPng(request, names[2])];
  try {
    // API: WebP ohne Metadaten, nur die erlaubten Breiten; Prüfung je Abruf (1.15, R-17: no-cache mit ETag)
    const display = await request.get(`/api/stored-files/${ids[0]}/display?w=1280`);
    expect(display.status()).toBe(200);
    expect(display.headers()["content-type"]).toMatch(/^image\/(webp|jpeg)/);
    expect(display.headers()["cache-control"]).toBe("private, no-cache");
    expect(display.headers()["etag"]).toBeTruthy();
    const body = await display.body();
    expect(body.includes(Buffer.from("GPS"))).toBe(false);
    expect(body.includes(Buffer.from("Exif"))).toBe(false);
    expect((await request.get(`/api/stored-files/${ids[0]}/display?w=999`)).status()).toBe(422);

    const contentRequests: string[] = [];
    const displayRequests: string[] = [];
    const track = (req: Request) => {
      const url = req.url();
      if (/\/api\/stored-files\/[^/]+\/content/.test(url)) contentRequests.push(url);
      if (/\/api\/stored-files\/[^/]+\/display\?w=/.test(url)) displayRequests.push(url);
    };
    page.on("request", track);

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/photos");
    await searchOwnPhotos(page, stem, 3);
    await page.locator(".photo-tile", { has: page.getByRole("checkbox", { name: `${names[0]} auswählen` }) }).locator(".photo-tile-preview").click();
    const dialog = page.getByRole("dialog").first();
    await expect(dialog).toHaveAttribute("aria-label", names[0]);
    await expect(dialog.getByTestId("photo-viewer-display")).toBeVisible();
    await expect(dialog.getByTestId("photo-viewer-display")).toHaveAttribute("srcset", /display\?w=1280 1280w, .*display\?w=2048 2048w/);
    expect(contentRequests).toEqual([]);

    // Tastatur: ←/→ blättern, die Ansicht des neuen Fotos erscheint, nie das Original
    const position = page.locator(".photo-viewer .photo-viewer-position");
    const startIndex = Number((await position.textContent())?.split("/")[0].trim());
    const [forward, back] = startIndex < 3 ? ["ArrowRight", "ArrowLeft"] : ["ArrowLeft", "ArrowRight"];
    await page.keyboard.press(forward);
    await expect(position).toHaveText(`${startIndex < 3 ? startIndex + 1 : startIndex - 1} / 3`);
    await expect(dialog.getByTestId("photo-viewer-display")).toBeVisible();
    await page.keyboard.press(back);
    await expect(position).toHaveText(`${startIndex} / 3`);
    await expect(dialog.getByTestId("photo-viewer-display")).toBeVisible();
    expect(contentRequests).toEqual([]);
    // Nachbarn wurden vorgeladen (Ansicht, nicht Original)
    expect(new Set(displayRequests.map((url) => url.split("/display")[0])).size).toBeGreaterThanOrEqual(2);

    // «Original laden» per Tastatur (Tab-Fluss): Original liegt danach über der Ansicht
    const loadOriginal = dialog.getByRole("button", { name: "Original laden" });
    await loadOriginal.focus();
    await page.keyboard.press("Enter");
    await expect(dialog.getByTestId("photo-viewer-original")).toBeVisible();
    expect(contentRequests.length).toBeGreaterThan(0);
    await expect(dialog.getByRole("button", { name: "Original laden" })).toHaveCount(0);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    page.off("request", track);

    for (const width of [1440, 390]) {
      for (const colorScheme of ["light", "dark"] as const) {
        await page.emulateMedia({ colorScheme });
        await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
        await page.goto("/photos");
        await searchOwnPhotos(page, stem, 3);
        await page.locator(".photo-tile", { has: page.getByRole("checkbox", { name: `${names[1]} auswählen` }) }).locator(".photo-tile-preview").click();
        await expect(page.getByTestId("photo-viewer-display")).toBeVisible();
        await expect(page.getByRole("button", { name: "Original laden" })).toBeVisible();
        await page.waitForTimeout(400); // Einblenden abgeschlossen
        await page.screenshot({ path: test.info().outputPath(`photo-display-${width}-${colorScheme}.png`) });
        await page.keyboard.press("Escape");
      }
    }
  } finally {
    await request.post("/api/files/bulk-delete", { data: { file_ids: ids } }).catch(() => {});
  }
});
