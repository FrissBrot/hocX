import { test, expect, request as playwrightRequest, type FileChooser } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { authFiles } from "./auth";

// Videos in der Abgabebox (1.10): ein Video über die öffentliche Abgabe-Seite einreichen (Datei-
// auswahl per Tastatur), danach verarbeitet es der media-worker wie ein Galerie-Video (Standbild,
// Wiedergabe) - es erscheint unter Fotos › Videos und lässt sich auf der Abgabe-Seite herunterladen.

// Eindeutige Datei je Lauf (sonst stilles Duplikat): «free»-Box mit Zufallsbytes ans Ende
async function uniqueVideo(target: string): Promise<string> {
  const data = await fs.readFile(path.resolve("e2e/fixtures/videos/sample-h264.mp4"));
  const payload = crypto.randomBytes(16);
  const box = Buffer.alloc(8 + payload.length);
  box.writeUInt32BE(box.length, 0);
  box.write("free", 4, "latin1");
  payload.copy(box, 8);
  await fs.writeFile(target, Buffer.concat([data, box]));
  return target;
}

test("Abgabebox: Video einreichen, verarbeiten und in der Galerie abspielen", async ({ browser }, testInfo) => {
  test.setTimeout(420_000);
  const api = await playwrightRequest.newContext({ baseURL: process.env.PLAYWRIGHT_BASE_URL, storageState: authFiles.admin });
  const suffix = `${Date.now()}`;
  const assignmentSlug = `e2e-video-${suffix}`;
  let assignmentId: string | undefined;

  try {
    const links = (await (await api.get("/api/submission-links")).json()) as { token: string; is_default: boolean }[];
    const linkToken = (links.find((link) => link.is_default) ?? links[0])?.token;
    expect(linkToken, "tenant has no Abgabe link").toBeTruthy();

    const createdAssignment = await api.post("/api/submission-assignments", {
      data: {
        title: `E2E Video ${suffix}`,
        public_slug: assignmentSlug,
        source_type: "manual",
        allowed_file_types: ["mp4", "mov"],
        max_files_per_element: 5,
        max_file_size_mb: 10,
        max_video_size_mb: 50,
        sort_order: "date",
      },
    });
    expect(createdAssignment.ok(), await createdAssignment.text()).toBeTruthy();
    const assignment = await createdAssignment.json();
    assignmentId = assignment.id;
    expect(assignment.max_video_size_mb).toBe(50);

    const videoPath = await uniqueVideo(testInfo.outputPath(`clip-${suffix}.mp4`));
    const publicContext = await browser.newContext({ baseURL: process.env.E2E_ABGABEBOX_BASE_URL, storageState: undefined });
    try {
      const detail = await (await publicContext.request.get(`/api/public/${linkToken}/assignments/${assignmentSlug}`)).json();
      expect(detail.max_video_size_mb).toBe(50);
      const elements = await (await publicContext.request.get(`/api/public/${linkToken}/assignments/${assignmentSlug}/elements`)).json();
      const elementRef = elements[0].element_ref as string;

      const publicPage = await publicContext.newPage();
      await publicPage.goto(`/${linkToken}/${assignmentSlug}/${elementRef}`);
      await expect(publicPage.locator(".drop-zone-hint")).toContainText("50 MB");
      // Tastatur: Ablagefläche fokussieren, Enter öffnet die Dateiauswahl
      let fileChooser: FileChooser | undefined;
      await expect(async () => {
        const fileChooserPromise = publicPage.waitForEvent("filechooser", { timeout: 2_000 });
        await publicPage.locator(".drop-zone").focus();
        await publicPage.keyboard.press("Enter");
        fileChooser = await fileChooserPromise;
      }).toPass({ timeout: 45_000 });
      await fileChooser!.setFiles(videoPath);
      await expect(publicPage.locator(".upload-video-hint")).toBeVisible();
      await expect(publicPage.getByRole("button", { name: "Abgeben" })).toBeEnabled();
      await publicPage.getByRole("button", { name: "Abgeben" }).click();
      await expect(publicPage.getByRole("heading", { name: "Danke, Abgabe eingegangen" })).toBeVisible({ timeout: 120_000 });
    } finally {
      await publicContext.close();
    }

    const rescan = await (await api.post(`/api/submission-assignments/${assignmentId}/rescan-pending`)).json();
    expect(rescan.infected).toBe(0);
    expect(rescan.still_pending, "ClamAV unreachable - upload stayed in quarantine").toBe(0);

    // media-worker: Standbild und Wiedergabe wie bei Galerie-Videos
    const search = encodeURIComponent(`e2e-video-${suffix}`);
    await expect
      .poll(
        async () => {
          const items = await (await api.get(`/api/files?only_images=true&media_kind=video&search=${search}&limit=10`)).json();
          return items.filter((item: { video_state: string; poster_url: string | null }) => item.video_state === "ready" && item.poster_url).length;
        },
        { message: "waiting for the media-worker to process the Abgabebox video", timeout: 240_000, intervals: [2_000] },
      )
      .toBe(1);
    const [item] = await (await api.get(`/api/files?only_images=true&media_kind=video&search=${search}&limit=10`)).json();
    expect(item).toMatchObject({ is_video: true, media_kind: "video" });
    expect(item.content_url).toContain("/api/submission-uploads/");
    const ranged = await api.get(item.playback_url, { headers: { Range: "bytes=0-99" } });
    expect(ranged.status()).toBe(206);
    expect(ranged.headers()["content-type"]).toBe("video/mp4");
    const download = await api.get(item.content_url);
    expect(download.ok()).toBeTruthy();
    expect((await download.body()).subarray(4, 8).toString("latin1")).toBe("ftyp");
  } finally {
    if (assignmentId) await api.delete(`/api/submission-assignments/${assignmentId}`).catch(() => {});
    await api.dispose();
  }
});
