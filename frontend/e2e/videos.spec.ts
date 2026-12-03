import { test, expect, type APIRequestContext, type Page } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { authFiles } from "./auth";

// Videos (1.8.0, Inkrement 1): Direkt-Upload, Verarbeitung im media-worker (H.264-MP4 bleibt Original,
// HEVC-MOV wird umgewandelt), Kachel mit Dauer, Foto-Ansicht mit <video>, Abspielen, Pfeiltasten nur
// ausserhalb des Players, Filter «Videos». Screenshots (hell/dunkel, 1440/390) nach test-results/videos-shots.
test.use({ storageState: authFiles.admin });

const SHOTS = "test-results/videos-shots";

// Eindeutige Datei je Lauf (sonst Duplikat): «free»-Box mit Zufallsbytes ans Ende
async function uniqueVideo(name: string): Promise<Buffer> {
  const data = await fs.readFile(path.join("e2e/fixtures/videos", name));
  const payload = crypto.randomBytes(16);
  const box = Buffer.alloc(8 + payload.length);
  box.writeUInt32BE(box.length, 0);
  box.write("free", 4, "latin1");
  payload.copy(box, 8);
  return Buffer.concat([data, box]);
}

async function uploadVideo(api: APIRequestContext, name: string, fixture: string, mimeType: string): Promise<string> {
  const buffer = await uniqueVideo(fixture);
  const response = await api.post("/api/files/gallery-uploads", { multipart: { files: { name, mimeType, buffer } } });
  expect(response.ok(), await response.text()).toBeTruthy();
  const job = await response.json();
  await expect
    .poll(async () => (await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json()).status, { timeout: 120_000 })
    .toBe("done");
  const detail = await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json();
  expect(detail.imported_items, JSON.stringify(detail.file_results)).toHaveLength(1);
  return detail.imported_items[0].id as string;
}

async function waitReady(api: APIRequestContext, stem: string, count: number) {
  await expect
    .poll(
      async () => {
        const items = await (await api.get(`/api/files?only_images=true&media_kind=video&search=${encodeURIComponent(stem)}&limit=10`)).json();
        return items.filter((item: { video_state: string; poster_url: string | null }) => item.video_state === "ready" && item.poster_url).length;
      },
      { timeout: 240_000, intervals: [2_000] },
    )
    .toBe(count);
}

async function shot(page: Page, name: string) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `${SHOTS}/${name}-${page.viewportSize()?.width}-${theme}.png` });
  }
}

test("Videos: hochladen, verarbeiten, ansehen, abspielen, mit Pfeiltasten blättern", async ({ page, request }) => {
  test.setTimeout(600_000);
  // Ein Wort ohne Bindestrich: die Suche zerlegt «video-…» in Teile und fände auch Videos anderer Specs
  const stem = `vidspec${Date.now()}`;
  const mp4 = `${stem}-a.mp4`;
  const mov = `${stem}-b.mov`;
  const mp4Id = await uploadVideo(request, mp4, "sample-h264.mp4", "video/mp4");
  const movId = await uploadVideo(request, mov, "sample-hevc.mov", "video/quicktime");
  await waitReady(request, stem, 2);

  const listed = await (await request.get(`/api/files?only_images=true&media_kind=video&search=${encodeURIComponent(stem)}&limit=10`)).json();
  const byId = Object.fromEntries(listed.map((item: { id: string }) => [item.id, item]));
  expect(byId[mp4Id]).toMatchObject({ is_video: true, is_image: false, media_kind: "video", video_playback_mode: "original" });
  expect(byId[movId]).toMatchObject({ is_video: true, video_playback_mode: "transcode" });
  expect(byId[movId].preview_url).toBeTruthy();
  // Fotos-Filter zeigt die Videos nicht
  const photosOnly = await (await request.get(`/api/files?only_images=true&media_kind=image&search=${encodeURIComponent(stem)}&limit=10`)).json();
  expect(photosOnly).toHaveLength(0);
  // Kopie ist ein abspielbares MP4 mit Range (206)
  const ranged = await request.get(`/api/stored-files/${movId}/playback`, { headers: { Range: "bytes=0-99" } });
  expect(ranged.status()).toBe(206);
  expect(ranged.headers()["content-type"]).toBe("video/mp4");

  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await page.goto("/photos");
    const search = page.getByPlaceholder(/^Suchen nach Name, Tag/);
    await expect(async () => {
      await search.fill(stem);
      await expect(page.locator(".photo-tile")).toHaveCount(2, { timeout: 10_000 });
    }).toPass({ timeout: 60_000 });
    await expect(page.locator(".photo-tile-badge-duration").first()).toHaveText(/0:0[23]/);
    await shot(page, "kachel");

    // Foto-Ansicht mit Video
    await page.locator(".photo-tile-preview-video").first().click();
    const video = page.locator("video.photo-viewer-video");
    await expect(video).toBeVisible({ timeout: 30_000 });
    await expect.poll(async () => video.evaluate((element: HTMLVideoElement) => element.readyState), { timeout: 30_000 }).toBeGreaterThan(0);
    await shot(page, "ansicht-video");

    if (width === 1440) {
      // Abspielen (stumm, damit Autoplay-Regeln nicht greifen)
      await video.evaluate(async (element: HTMLVideoElement) => {
        element.muted = true;
        await element.play();
      });
      await expect.poll(async () => video.evaluate((element: HTMLVideoElement) => element.currentTime), { timeout: 20_000 }).toBeGreaterThan(0);
      // Fokus im Player: Pfeiltasten gehören dem Player, das Medium bleibt
      const position = page.locator(".photo-viewer .photo-viewer-position");
      const before = await position.textContent();
      await video.focus();
      await page.keyboard.press("ArrowRight");
      await expect(position).toHaveText(before ?? "");
      // Fokus ausserhalb: Pfeil wechselt zum anderen Video
      await page.locator(".photo-viewer").first().evaluate((element: HTMLElement) => element.focus());
      const startIndex = Number(before?.split("/")[0].trim());
      await page.keyboard.press(startIndex < 2 ? "ArrowRight" : "ArrowLeft");
      await expect(position).not.toHaveText(before ?? "");
    }
    await page.keyboard.press("Escape");
  }

  // Upload-Dialog und Einstellung «Abspielkopien speichern»
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await page.goto("/photos");
    // Desktop: «Fotos hinzufügen» im Kopf, Smartphone: schwebender Knopf «Bilder»
    await page.getByRole("button", { name: width === 390 ? /^Bilder/ : "Fotos hinzufügen" }).first().click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await shot(page, "upload-dialog");
    await page.keyboard.press("Escape");
    await page.goto("/tenant-settings/abo");
    await page.waitForLoadState("networkidle");
    const setting = page.locator("#media-settings");
    if (await setting.count()) await setting.scrollIntoViewIfNeeded();
    await shot(page, "einstellung");
  }
});
