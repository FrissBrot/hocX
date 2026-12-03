import { test, expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { authFiles } from "./auth";

// Live Photos abspielen (Fix 1.12): Foto und Clip werden über die Apple-Kennung gepaart, der Clip
// liegt im Foto-Viewer exakt auf der sichtbaren Bildfläche (kein Rand des Standbilds) und ist
// richtig gedreht. Fixture: Hochformat-Foto 4:5 (zugeschnitten wie ein bearbeiteter iPhone-Export)
// + 4:3-Clip, gespeichert quer mit 90°-Display-Matrix wie vom iPhone. Screenshots hell/dunkel,
// 1440/390 nach test-results/live-photo-shots.
test.use({ storageState: authFiles.admin });

const SHOTS = "test-results/live-photo-shots";
const FIXTURES = "e2e/fixtures/live";

// Eindeutige Bytes je Lauf (exakte Duplikate werden übersprungen): JPEG-Kommentar, MOV-free-Box
function uniqueJpeg(data: Buffer): Buffer {
  const text = Buffer.from(`hocx-e2e-${crypto.randomBytes(8).toString("hex")}`, "latin1");
  const segment = Buffer.alloc(4);
  segment.writeUInt16BE(0xfffe, 0);
  segment.writeUInt16BE(text.length + 2, 2);
  return Buffer.concat([data.subarray(0, 2), segment, text, data.subarray(2)]);
}

function uniqueMov(data: Buffer): Buffer {
  const payload = crypto.randomBytes(16);
  const box = Buffer.alloc(8 + payload.length);
  box.writeUInt32BE(box.length, 0);
  box.write("free", 4, "latin1");
  payload.copy(box, 8);
  return Buffer.concat([data, box]);
}

async function uploadLivePhoto(api: APIRequestContext, stem: string): Promise<string> {
  const photo = uniqueJpeg(await fs.readFile(path.join(FIXTURES, "live-portrait.jpg")));
  const clip = uniqueMov(await fs.readFile(path.join(FIXTURES, "live-portrait.mov")));
  const form = new FormData();
  form.append("files", new Blob([new Uint8Array(photo)], { type: "image/jpeg" }), `${stem}.jpeg`);
  form.append("files", new Blob([new Uint8Array(clip)], { type: "video/quicktime" }), `${stem}.MOV`);
  const response = await api.post("/api/files/gallery-uploads", { multipart: form });
  expect(response.ok(), await response.text()).toBeTruthy();
  const job = await response.json();
  await expect
    .poll(async () => (await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json()).status, { timeout: 120_000 })
    .toBe("done");
  const detail = await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json();
  expect(detail.imported_items, JSON.stringify(detail.file_results)).toHaveLength(1);
  const id = detail.imported_items[0].id as string;
  // Der media-worker wandelt den Clip um, erst dann gibt es live_video_url
  await expect
    .poll(
      async () => {
        const items = await (await api.get(`/api/files?only_images=true&search=${encodeURIComponent(stem)}&limit=5`)).json();
        return items.find((item: { id: string }) => item.id === id)?.live_video_url ?? null;
      },
      { timeout: 240_000, intervals: [2_000] },
    )
    .not.toBeNull();
  return id;
}

async function shot(page: Page, name: string) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `${SHOTS}/${name}-${page.viewportSize()?.width}-${theme}.png` });
  }
}

// Sichtbare Fläche eines <img> mit object-fit: contain (Seitenkoordinaten)
async function visibleImageRect(image: Locator) {
  return image.evaluate((element: HTMLImageElement) => {
    const rect = element.getBoundingClientRect();
    const scale = Math.min(rect.width / element.naturalWidth, rect.height / element.naturalHeight);
    const width = element.naturalWidth * scale;
    const height = element.naturalHeight * scale;
    return { x: rect.x + (rect.width - width) / 2, y: rect.y + (rect.height - height) / 2, width, height };
  });
}

function expectSameRect(actual: { x: number; y: number; width: number; height: number } | null, expected: { x: number; y: number; width: number; height: number }) {
  expect(actual).not.toBeNull();
  for (const key of ["x", "y", "width", "height"] as const) expect(Math.abs(actual![key] - expected[key]), key).toBeLessThan(1.5);
}

test("Live Photo: Clip deckt genau das Foto, richtig gedreht, Desktop und Smartphone", async ({ page, request }) => {
  test.setTimeout(600_000);
  const stem = `livespec${Date.now()}`;
  const id = await uploadLivePhoto(request, stem);
  try {
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.goto("/photos");
      const search = page.getByPlaceholder(/^Suchen nach Name, Tag/);
      await expect(async () => {
        await search.fill(stem);
        await expect(page.locator(".photo-tile")).toHaveCount(1, { timeout: 10_000 });
      }).toPass({ timeout: 60_000 });
      const tile = page.locator(".photo-tile").first();
      await expect(tile.locator(".photo-tile-badge-live")).toBeVisible();

      if (width === 1440) {
        // Raster: Vorschau beim Überfahren füllt die Kachel
        await tile.hover();
        const tileClip = tile.locator("video.photo-tile-live-video-playing");
        await expect(tileClip).toBeVisible({ timeout: 30_000 });
        expectSameRect(await tileClip.boundingBox(), (await tile.locator(".photo-tile-preview").boundingBox())!);
        await shot(page, "kachel-live");
        await page.mouse.move(0, 0);
      }

      await tile.locator(".photo-tile-preview").click();
      // Zeiger weg von der Bühne (Seitenleiste unten rechts): Überfahren spielt sonst ohnehin ab
      await page.mouse.move(width - 4, (width === 390 ? 844 : 900) - 4);
      const image = page.locator(".photo-viewer-img:not(.photo-viewer-img-layer)");
      await expect(image).toBeVisible();
      await expect.poll(() => image.evaluate((element: HTMLImageElement) => element.complete && element.naturalWidth > 0)).toBe(true);
      await shot(page, "viewer-standbild");

      // Tastatur: Live-Knopf per Tab-Fokus und Enter (Touch/Tastatur-Weg)
      const live = page.getByRole("button", { name: "Live Photo abspielen" });
      await live.focus();
      await page.keyboard.press("Enter");
      await expect(live).toHaveAttribute("aria-pressed", "true");
      const clip = page.locator("video.photo-viewer-live-video");
      await expect(clip).toHaveClass(/photo-viewer-live-video-playing/, { timeout: 30_000 });
      await expect.poll(() => clip.evaluate((element: HTMLVideoElement) => element.currentTime), { timeout: 20_000 }).toBeGreaterThan(0);

      // Richtig gedreht: Hochformat wie das Foto (Clip 3:4, Foto 4:5)
      const dims = await clip.evaluate((element: HTMLVideoElement) => ({ width: element.videoWidth, height: element.videoHeight }));
      expect(dims.height).toBeGreaterThan(dims.width);
      expect(Math.abs(dims.width / dims.height - 3 / 4)).toBeLessThan(0.01);
      // Exakt auf der sichtbaren Bildfläche, füllt sie (object-fit: cover) - kein Rand des Standbilds
      expectSameRect(await clip.boundingBox(), await visibleImageRect(image));
      expect(await clip.evaluate((element) => getComputedStyle(element).objectFit)).toBe("cover");
      await clip.evaluate((element: HTMLVideoElement) => element.pause());
      await shot(page, "viewer-live");

      // Zweites Enter: zurück zum Standbild
      await live.focus();
      await page.keyboard.press("Enter");
      await expect(live).toHaveAttribute("aria-pressed", "false");
      await expect(clip).not.toHaveClass(/photo-viewer-live-video-playing/);
      await page.keyboard.press("Escape");
    }
  } finally {
    await request.post("/api/files/bulk-delete", { data: { file_ids: [id] } }).catch(() => {});
  }
});

test("Live Photo erneut hochladen: Bild schon da, Live-Video kommt an das vorhandene Foto", async ({ page, request }) => {
  test.setTimeout(600_000);
  const stem = `livereup${Date.now()}`;
  const photo = uniqueJpeg(await fs.readFile(path.join(FIXTURES, "live-portrait.jpg")));
  const clip = uniqueMov(await fs.readFile(path.join(FIXTURES, "live-portrait.mov")));
  // 1. Nur das Foto (wie nach dem Entfernen eines falschen Clips): kein Live-Knopf
  const form = new FormData();
  form.append("files", new Blob([new Uint8Array(photo)], { type: "image/jpeg" }), `${stem}.jpeg`);
  const first = await request.post("/api/files/gallery-uploads", { multipart: form });
  expect(first.ok(), await first.text()).toBeTruthy();
  const firstJob = await first.json();
  await expect.poll(async () => (await (await request.get(`/api/files/gallery-upload-jobs/${firstJob.id}`)).json()).status, { timeout: 120_000 }).toBe("done");
  const id = (await (await request.get(`/api/files/gallery-upload-jobs/${firstJob.id}`)).json()).imported_items[0].id as string;
  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/photos");
    // 2. Im Upload-Dialog Foto und Clip erneut wählen: der Vorab-Abgleich überspringt das Paar nicht
    await page.getByRole("button", { name: "Fotos hinzufügen", exact: true }).click();
    const modal = page.getByRole("dialog", { name: "Bilder hochladen" });
    const chooser = page.waitForEvent("filechooser");
    await modal.getByText("Bilder hierher ziehen").click();
    await (await chooser).setFiles([
      { name: `${stem}.jpeg`, mimeType: "image/jpeg", buffer: photo },
      { name: `${stem}.MOV`, mimeType: "video/quicktime", buffer: clip },
    ]);
    await expect(modal.locator(".gallery-upload-file-list")).toContainText(`${stem}.MOV`);
    await shot(page, "reupload-dialog");
    const uploaded = page.waitForResponse((response) => response.url().endsWith("/api/files/gallery-uploads") && response.request().method() === "POST");
    // Tastatur: Upload-Knopf fokussieren und mit Enter auslösen
    await page.getByRole("button", { name: "1 Bild hochladen" }).focus();
    await page.keyboard.press("Enter");
    const response = await uploaded;
    expect(response.ok(), await response.text()).toBeTruthy();
    const job = await response.json();
    await expect.poll(async () => (await (await request.get(`/api/files/gallery-upload-jobs/${job.id}`)).json()).status, { timeout: 120_000 }).toBe("done");
    const detail = await (await request.get(`/api/files/gallery-upload-jobs/${job.id}`)).json();
    expect(detail.file_results).toEqual([expect.objectContaining({ status: "metadata_updated", applied: expect.arrayContaining(["live_video"]) })]);
    // Kein zweites Foto, aber nach dem Umwandeln ein Live-Video am vorhandenen
    await expect
      .poll(
        async () => {
          const items = await (await request.get(`/api/files?only_images=true&search=${encodeURIComponent(stem)}&limit=5`)).json();
          return items.map((item: { id: string; live_video_url: string | null }) => [item.id, Boolean(item.live_video_url)]);
        },
        { timeout: 240_000, intervals: [2_000] },
      )
      .toEqual([[id, true]]);

    await page.keyboard.press("Escape");
    await page.goto("/photos");
    await page.getByPlaceholder(/^Suchen nach Name, Tag/).fill(stem);
    await expect(page.locator(".photo-tile")).toHaveCount(1, { timeout: 30_000 });
    await page.locator(".photo-tile .photo-tile-preview").first().click();
    await page.mouse.move(1, 1);
    await expect(page.getByRole("button", { name: "Live Photo abspielen" })).toBeVisible();
    await shot(page, "reupload-viewer");
  } finally {
    await request.post("/api/files/bulk-delete", { data: { file_ids: [id] } }).catch(() => {});
  }
});
