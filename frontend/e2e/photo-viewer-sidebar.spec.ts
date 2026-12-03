import { test, expect, type APIRequestContext, type Page } from "@playwright/test";
import fs from "node:fs/promises";
import path from "node:path";
import { authFiles } from "./auth";
import { uniquePng } from "./unique-fixture";

// Seitenleiste der Foto-Ansicht nach Design «hocX Ablage Aktionen» (Teil Foto-Ansicht): Kopf mit
// Dateiname/Datum/Schliessen, Werkzeugleiste mit kleinen Symbolknöpfen, Kontextzeilen mit je einer
// Aktion, Tags mit eingeklappten Suchbegriffen, Details/Analyse zugeklappt. Bedienung nur mit der
// Tastatur und Aufnahmen Light/Dark 1440/390 für den Abgleich mit dem Design.
test.use({ storageState: authFiles.admin });

const PREFIX = process.env.DESIGN_SHOT_PREFIX ?? "photo-viewer-sidebar";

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

async function searchOwnPhotos(page: Page, stem: string, count: number) {
  const search = page.getByPlaceholder(/^Suchen nach Name, Tag/);
  await expect(async () => {
    await search.fill(stem);
    await expect(search).toHaveValue(stem);
    await expect(page.locator(".photo-tile")).toHaveCount(count, { timeout: 10_000 });
  }).toPass({ timeout: 90_000 });
}

async function openViewer(page: Page, stem: string, name: string) {
  await page.goto("/photos");
  await searchOwnPhotos(page, stem, 1);
  await page.locator(".photo-tile").first().locator(".photo-tile-preview").click();
  await expect(page.getByRole("dialog", { name })).toBeVisible();
  // Kontext erst nach den Metadaten vollständig (Aufnahmedatum mit «Ändern»)
  await expect(page.getByRole("button", { name: "Aufnahmedatum ändern" })).toBeVisible();
}

test("Foto-Ansicht: Seitenleiste mit Werkzeugleiste und Kontextzeilen, nur mit der Tastatur", async ({ page, request }) => {
  test.setTimeout(240_000);
  const stem = `seitenleiste-${Date.now()}`;
  const name = `${stem}.png`;
  const id = await uploadPhoto(request, name);
  // Best-of gilt je Album: das Foto in ein eigenes Album legen (wie photo-viewer.spec.ts)
  const album = await (await request.post("/api/files/albums", { data: { name: stem } })).json();
  try {
    expect((await request.post(`/api/files/albums/${album.id}/items`, { data: { file_ids: [id] } })).ok()).toBeTruthy();
    expect((await request.patch(`/api/stored-files/${id}/tags`, { data: { tags: ["Sommerlager"] } })).ok()).toBeTruthy();
    await page.setViewportSize({ width: 1440, height: 900 });
    await openViewer(page, stem, name);
    const dialog = page.getByRole("dialog", { name });

    // Kopf: Dateiname und Schliessen; Werkzeugleiste mit Namen und Tooltip
    const header = dialog.locator(".photo-viewer-header");
    await expect(header).toContainText(name);
    const toolbar = dialog.getByRole("toolbar", { name: "Aktionen" });
    const best = toolbar.getByRole("button", { name: /Best-of/ });
    await expect(best).toHaveAttribute("title", "Best-of umschalten (B)");
    await expect(toolbar.getByRole("link", { name: "Herunterladen" })).toBeVisible();
    await expect(toolbar.getByRole("button", { name: "Löschen" })).toHaveAttribute("title", "In den Papierkorb (Entf)");
    // Papierkorb rechts abgesetzt
    const toolbarBox = (await toolbar.boundingBox())!;
    const trashBox = (await toolbar.getByRole("button", { name: "Löschen" }).boundingBox())!;
    expect(toolbarBox.x + toolbarBox.width - (trashBox.x + trashBox.width)).toBeLessThan(24);

    // Kontextzeilen: Aufnahmedatum, Termin, Ort mit je einer Aktion
    const context = dialog.getByRole("region", { name: "Kontext" });
    await expect(context.getByTestId("photo-viewer-ctx-date")).toContainText("Aufnahmedatum");
    await expect(context.getByTestId("photo-viewer-ctx-event")).toContainText("Termin");
    await expect(context.getByTestId("photo-viewer-ctx-place")).toContainText("Kein Ort");
    await expect(context.getByRole("button", { name: "Ort setzen" })).toBeVisible();

    // ── Tastatur: Schliessen → Tab in die Werkzeugleiste, Pfeile wandern darin
    await header.getByRole("button", { name: "Schliessen" }).focus();
    await page.keyboard.press("Tab");
    await expect(best).toBeFocused();
    await page.keyboard.press("ArrowRight");
    await expect(toolbar.getByRole("link", { name: "Herunterladen" })).toBeFocused();
    await page.keyboard.press("End");
    await expect(toolbar.getByRole("button", { name: "Löschen" })).toBeFocused();
    await page.keyboard.press("Home");
    await expect(best).toBeFocused();
    // Best-of per Enter auf dem Knopf an und wieder aus
    const before = await best.getAttribute("aria-pressed");
    await page.keyboard.press("Enter");
    await expect(best).toHaveAttribute("aria-pressed", before === "true" ? "false" : "true");
    await page.keyboard.press("Enter");
    await expect(best).toHaveAttribute("aria-pressed", before ?? "false");

    // «Ändern» beim Aufnahmedatum öffnet den Dialog der Galerie; Escape schliesst nur ihn
    const change = context.getByRole("button", { name: "Aufnahmedatum ändern" });
    await change.focus();
    await expect(change).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("dialog", { name: "Aufnahmedatum ändern" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog", { name: "Aufnahmedatum ändern" })).toHaveCount(0);
    await expect(dialog).toBeVisible();

    // Suchbegriffe eingeklappt, per Tastatur aufklappen
    const keywords = dialog.getByRole("button", { name: /^Suchbegriffe \(nur für die Suche\) · \d+$/ });
    await keywords.focus();
    await page.keyboard.press("Enter");
    await expect(dialog.getByRole("button", { name: "Suchbegriffe ausblenden" })).toHaveAttribute("aria-expanded", "true");
    await expect(dialog.getByRole("textbox", { name: "Suchbegriffe" })).toBeVisible();
    await page.keyboard.press("Enter");

    // Details zugeklappt, Enter auf dem Titel klappt auf
    const details = dialog.locator("details", { has: page.getByRole("heading", { name: "Details" }) });
    await expect(details).not.toHaveAttribute("open", "");
    await details.locator("summary").focus();
    await page.keyboard.press("Enter");
    await expect(details).toHaveAttribute("open", "");
    await expect(details.getByText("Bildmasse")).toBeVisible();
    await page.keyboard.press("Enter");

    // Shortcuts ausserhalb der Werkzeugleiste unverändert: B schaltet Best-of
    await header.getByRole("button", { name: "Schliessen" }).focus();
    const pressed = await best.getAttribute("aria-pressed");
    await page.keyboard.press("b");
    await expect(best).toHaveAttribute("aria-pressed", pressed === "true" ? "false" : "true");
    await page.keyboard.press("b");
    await expect(best).toHaveAttribute("aria-pressed", pressed ?? "false");

    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);

    // ── Aufnahmen Light/Dark bei 1440 und 390 px (390: oben und zur Seitenleiste gescrollt). Je Breite
    // neu laden: unter 640 px rendert die App die mobile Oberfläche.
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
      await openViewer(page, stem, name);
      const view = page.getByRole("dialog", { name });
      // kein waagrechtes Scrollen
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow, `waagrechtes Scrollen bei ${width} px`).toBeLessThanOrEqual(0);
      await expect(view.getByRole("toolbar", { name: "Aktionen" })).toBeVisible();
      for (const theme of ["light", "dark"] as const) {
        await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
        await page.waitForTimeout(500);
        await view.locator(".photo-viewer-body").evaluate((element) => element.scrollTo(0, 0));
        await page.screenshot({ path: `test-results/${PREFIX}-${theme}-${width}.png` });
        if (width === 390) {
          await view.getByRole("region", { name: "Kontext" }).evaluate((element) => element.scrollIntoView({ block: "start" }));
          await page.waitForTimeout(300);
          await page.screenshot({ path: `test-results/${PREFIX}-sidebar-${theme}-${width}.png` });
        }
      }
      await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
      await page.keyboard.press("Escape");
      await expect(page.getByRole("dialog")).toHaveCount(0);
    }
  } finally {
    await request.post("/api/files/bulk-delete", { data: { file_ids: [id] } }).catch(() => {});
    if (album?.id) await request.delete(`/api/files/albums/${album.id}`).catch(() => {});
  }
});
