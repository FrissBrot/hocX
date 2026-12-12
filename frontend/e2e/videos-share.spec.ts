import { test, expect, type APIRequestContext, type Page } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { authFiles } from "./auth";

// Videos in öffentlichen Freigabe-Links (1.10, Inkrement 2): Link mit ausgeblendetem Datum/Kamera,
// öffentliche Seite mit Play-Symbol und Dauer, Abspielen in der Vollbild-Ansicht (Range), Pfeiltasten
// nur ausserhalb des Players, Escape schliesst. Screenshots (hell/dunkel, 1440/390) nach
// test-results/videos-share-shots.
test.use({ storageState: authFiles.admin });

const SHOTS = "test-results/videos-share-shots";

async function uniqueVideo(name: string): Promise<Buffer> {
  const data = await fs.readFile(path.join("e2e/fixtures/videos", name));
  const payload = crypto.randomBytes(16);
  const box = Buffer.alloc(8 + payload.length);
  box.writeUInt32BE(box.length, 0);
  box.write("free", 4, "latin1");
  payload.copy(box, 8);
  return Buffer.concat([data, box]);
}

async function uploadVideo(api: APIRequestContext, name: string): Promise<string> {
  const response = await api.post("/api/files/gallery-uploads", {
    multipart: { files: { name, mimeType: "video/mp4", buffer: await uniqueVideo("sample-h264.mp4") } },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  const job = await response.json();
  await expect
    .poll(async () => (await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json()).status, { timeout: 120_000 })
    .toBe("done");
  const detail = await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json();
  expect(detail.imported_items, JSON.stringify(detail.file_results)).toHaveLength(1);
  return detail.imported_items[0].id as string;
}

async function shot(page: Page, name: string) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `${SHOTS}/${name}-${page.viewportSize()?.width}-${theme}.png` });
  }
}

test("Videos im öffentlichen Link: abspielen, blättern, Datum und Kamera ausgeblendet", async ({ page, request }) => {
  test.setTimeout(600_000);
  const stem = `share-video-${Date.now()}`;
  const first = await uploadVideo(request, `${stem}-a.mp4`);
  const second = await uploadVideo(request, `${stem}-b.mp4`);
  await expect
    .poll(
      async () => {
        const items = await (await request.get(`/api/files?only_images=true&media_kind=video&search=${encodeURIComponent(stem)}&limit=10`)).json();
        // Suche ist unscharf (findet bei einem Retry auch die Videos des ersten Versuchs): nur die eigenen zählen
        return items.filter(
          (item: { id: string; video_state: string; poster_url: string | null }) =>
            (item.id === first || item.id === second) && item.video_state === "ready" && item.poster_url,
        ).length;
      },
      { timeout: 240_000, intervals: [2_000] },
    )
    .toBe(2);

  const created = await request.post("/api/share-links", {
    data: { name: stem, file_ids: [first, second], share_capture_date: false, share_camera: false, share_location: false },
  });
  expect(created.ok(), await created.text()).toBeTruthy();
  const link = await created.json();
  const token = String(link.url).replace("/share/", "");

  const share = await (await request.get(`/api/public/share/${token}`)).json();
  expect(share.files).toHaveLength(2);
  for (const file of share.files) {
    expect(file).toMatchObject({ is_video: true, video_state: "ready" });
    expect(file.taken_at).toBeNull();
  }
  const ranged = await request.get(share.files[0].view_url, { headers: { Range: "bytes=0-99" } });
  expect(ranged.status()).toBe(206);
  expect(ranged.headers()["x-robots-tag"]).toContain("noindex");

  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await page.goto(`/share/${token}`);
    await expect(page.locator(".public-share-play").first()).toBeVisible();
    await shot(page, "seite");

    // Tastatur: Kachel fokussieren und mit Enter öffnen
    const tile = page.getByRole("button", { name: `${stem}-a.mp4 öffnen` });
    await tile.focus();
    await page.keyboard.press("Enter");
    const video = page.locator("video.public-share-viewer-video");
    await expect(video).toBeVisible({ timeout: 30_000 });
    await expect.poll(async () => video.evaluate((element: HTMLVideoElement) => element.readyState), { timeout: 30_000 }).toBeGreaterThan(0);
    await shot(page, "ansicht");

    if (width === 1440) {
      await video.evaluate(async (element: HTMLVideoElement) => {
        element.muted = true;
        await element.play();
      });
      await expect.poll(async () => video.evaluate((element: HTMLVideoElement) => element.currentTime), { timeout: 20_000 }).toBeGreaterThan(0);
      // Fokus im Player: Pfeiltasten gehören dem Player
      const dialog = page.getByRole("dialog");
      await video.focus();
      await page.keyboard.press("ArrowRight");
      await expect(dialog).toHaveAttribute("aria-label", `${stem}-a.mp4`);
      // Fokus ausserhalb: zum nächsten Video
      await dialog.evaluate((element: HTMLElement) => element.focus());
      await page.keyboard.press("ArrowRight");
      await expect(dialog).toHaveAttribute("aria-label", `${stem}-b.mp4`);
    }
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
  }
});
