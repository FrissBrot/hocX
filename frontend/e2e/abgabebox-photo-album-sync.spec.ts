import { test, expect, request as playwrightRequest, type FileChooser } from "@playwright/test";
import path from "node:path";
import { authFiles } from "./auth";

// Abgabebox photo -> auto-album sync, end to end across both services: a visitor uploads a
// photo through the public Abgabebox upload page (abgabebox-frontend + abgabebox-backend,
// writing into the same Postgres database via the least-privileged hocx_abgabebox role),
// main.py's abgabebox_rescan_loop promotes it from quarantine to a clean StoredFile, and
// main.py's photo_album_sync_loop (photo_album_service.sync_submission_uploads) then folds it
// into that Abgabe's auto-generated album. This whole feature was dead from the 1.1 merge
// until the 2026-09-17 audit fix (see backend/tests/test_app_lifespan_smoke.py's docstring) -
// every existing test for it (test_photo_album_sync.py) calls sync_submission_uploads()
// directly, never through the actual loop, and nothing anywhere drove a real public upload
// into it. This is the one test that proves the whole chain at the app level.
//
// Historical note (resolved): this used to fail before ever reaching the album-sync
// assertions - upload-form.tsx's effects/handlers (the dev captcha auto-bypass, the drop-zone's
// onChange) never ran, leaving "Abgeben" disabled. Root cause: abgabebox-frontend's `next dev`
// rejected the HMR websocket from the 127.0.0.1 origin this stack uses (Next 16 blocks
// cross-origin dev resources by default), so the page never hydrated - fixed by
// allowedDevOrigins in abgabebox-frontend/next.config.mjs, same as frontend/next.config.mjs.
// Do not work around a missing captcha token / file selection here (e.g. by driving the upload
// via a raw API call) - the point of this test is real UI-level coverage of this exact flow.
test("a public Abgabebox photo upload is folded into its Abgabe-Element auto-album", async ({ page, browser }) => {
  test.setTimeout(180_000);
  const api = await playwrightRequest.newContext({ baseURL: process.env.PLAYWRIGHT_BASE_URL, storageState: authFiles.admin });
  const suffix = `${Date.now()}`;
  let assignmentId: string | undefined;
  let eventId: string | undefined;

  try {
    // The Abgabebox is reached via a link token (not the tenant slug) - every tenant has a
    // default link, which new Abgaben are attached to automatically.
    const linksResponse = await api.get("/api/submission-links");
    expect(linksResponse.ok(), await linksResponse.text()).toBeTruthy();
    const links = (await linksResponse.json()) as { token: string; is_default: boolean }[];
    const linkToken = (links.find((link) => link.is_default) ?? links[0])?.token;
    expect(linkToken, "tenant has no Abgabe link").toBeTruthy();

    const tag = `e2e-abgabe-${suffix}`;
    const createdEvent = await api.post("/api/events", {
      data: { event_date: new Date().toISOString().slice(0, 10), title: `E2E Termin ${suffix}`, tag },
    });
    expect(createdEvent.ok(), await createdEvent.text()).toBeTruthy();
    const event = await createdEvent.json();
    eventId = event.id;

    const assignmentSlug = `e2e-abgabe-${suffix}`;
    const createdAssignment = await api.post("/api/submission-assignments", {
      data: {
        title: `E2E Abgabe ${suffix}`,
        public_slug: assignmentSlug,
        source_type: "events",
        tag_filter: tag,
        offset_days_before: 30,
        offset_days_after: 30,
        allowed_file_types: ["jpg", "jpeg", "png"],
        max_files_per_element: 10,
        max_file_size_mb: 10,
        sort_order: "date",
      },
    });
    expect(createdAssignment.ok(), await createdAssignment.text()).toBeTruthy();
    const assignment = await createdAssignment.json();
    assignmentId = assignment.id;

    // Public, unauthenticated upload through the real Abgabebox page - a separate frontend
    // service/origin, so a fresh, storageState-less browser context (not `page`, which
    // carries the main app's admin session).
    const publicContext = await browser.newContext({ baseURL: process.env.E2E_ABGABEBOX_BASE_URL, storageState: undefined });
    try {
      const publicPage = await publicContext.newPage();
      const elementsResponse = await publicContext.request.get(
        `/api/public/${linkToken}/assignments/${assignmentSlug}/elements`
      );
      expect(elementsResponse.ok(), await elementsResponse.text()).toBeTruthy();
      const elements = await elementsResponse.json();
      expect(elements.length).toBeGreaterThan(0);
      const elementRef = elements[0].element_ref as string;

      await publicPage.goto(`/${linkToken}/${assignmentSlug}/${elementRef}`);
      // A real filechooser interaction (via the visible drop-zone's own click handler),
      // not a direct setInputFiles() on the hidden #files input - see
      // the same input-vs-state quirk once noted in gallery-upload-cycle-target.spec.ts (removed in 1.12).
      // Kein waitForLoadState("networkidle"): im Dev-Stack wird das Netz der Abgabebox nie
      // still (Wartungsstatus-Abfrage, HMR). Stattdessen klicken, bis die hydrierte Seite den
      // Dateidialog öffnet.
      let fileChooser: FileChooser | undefined;
      await expect(async () => {
        const fileChooserPromise = publicPage.waitForEvent("filechooser", { timeout: 2_000 });
        await publicPage.locator(".drop-zone").click();
        fileChooser = await fileChooserPromise;
      }).toPass({ timeout: 45_000 });
      await fileChooser!.setFiles(path.resolve("e2e/fixtures/photos/sample.png"));
      await expect(publicPage.getByRole("button", { name: "Abgeben" })).toBeEnabled();
      await publicPage.getByRole("button", { name: "Abgeben" }).click();
      await expect(publicPage.getByRole("heading", { name: "Danke, Abgabe eingegangen" })).toBeVisible({ timeout: 30_000 });
    } finally {
      await publicContext.close();
    }

    // Stage 1: make sure the upload is out of quarantine (scan_status pending -> clean) via
    // the same manual per-assignment trigger the Abgabebox admin screen itself uses - a real,
    // already-existing feature, not something added for this test. The public upload already
    // scans inline (abgabebox-backend's scan_many), so with ClamAV up the file is normally
    // clean before this call and there is nothing left to promote (`clean` is then 0); the
    // rescan only does work if clamd was still starting when the upload came in. Either way
    // nothing may be left pending or infected afterwards - that, not `clean > 0`, is the
    // order-independent precondition for the album sync below.
    const rescan = await api.post(`/api/submission-assignments/${assignmentId}/rescan-pending`);
    expect(rescan.ok(), await rescan.text()).toBeTruthy();
    const rescanResult = await rescan.json();
    expect(rescanResult.infected).toBe(0);
    expect(rescanResult.still_pending, "ClamAV unreachable - upload stayed in quarantine").toBe(0);

    // Stage 2: photo_album_sync_loop has no manual trigger (see docker-compose.e2e.yml's
    // PHOTO_ALBUM_SYNC_INTERVAL_MINUTES override) - poll for the real background loop's own
    // next tick to fold the now-clean file into its Abgabe-Element album.
    await expect
      .poll(
        async () => {
          const albums = await (await api.get("/api/files/albums")).json();
          const elementAlbum = albums.find(
            (album: { kind: string; name: string }) => album.kind === "submission_element" && album.name.includes(`E2E Abgabe ${suffix}`)
          );
          return elementAlbum?.photo_count ?? 0;
        },
        { message: "waiting for photo_album_sync_loop to fold the upload into its Abgabe-Element album", timeout: 90_000, intervals: [2_000, 5_000] }
      )
      .toBeGreaterThan(0);
  } finally {
    if (assignmentId) await api.delete(`/api/submission-assignments/${assignmentId}`).catch(() => {});
    if (eventId) await api.delete(`/api/events/${eventId}`).catch(() => {});
    await api.dispose();
  }
});
