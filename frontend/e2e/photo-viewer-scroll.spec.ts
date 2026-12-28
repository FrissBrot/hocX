import { test, expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import fs from "node:fs/promises";
import path from "node:path";
import { authFiles } from "./auth";
import { uniquePng } from "./unique-fixture";

// Foto-Ansicht schliessen (Esc/✕): ohne Blättern exakt dieselbe Scrollposition wie vor dem Öffnen,
// nach dem Blättern nur so weit scrollen, dass die Kachel des zuletzt gezeigten Fotos sichtbar ist,
// Fokus auf dieser Kachel. Lange Galerie (Zeitleiste, virtualisiert), 1440 und 390 px.
test.use({ storageState: authFiles.admin });

const COUNT = 60;

async function uploadMany(api: APIRequestContext, stem: string): Promise<string[]> {
  const sample = await fs.readFile(path.join("e2e/fixtures/photos/sample.png"));
  const ids: string[] = [];
  // höchstens 50 Dateien je Upload-Auftrag
  for (let batch = 0; batch < COUNT; batch += 30) {
    const form = new FormData();
    for (let index = batch; index < Math.min(COUNT, batch + 30); index++) {
      const name = `${stem}-${String(index).padStart(2, "0")}.png`;
      form.append("files", new Blob([new Uint8Array(uniquePng(sample))], { type: "image/png" }), name);
    }
    const response = await api.post("/api/files/gallery-uploads", { multipart: form });
    expect(response.ok(), await response.text()).toBeTruthy();
    const job = await response.json();
    await expect
      .poll(async () => (await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json()).status, { timeout: 120_000 })
      .toBe("done");
    const detail = await (await api.get(`/api/files/gallery-upload-jobs/${job.id}`)).json();
    ids.push(...detail.imported_items.map((item: { id: string }) => item.id));
  }
  return ids;
}

async function showOwnPhotos(page: Page, stem: string) {
  const search = page.getByPlaceholder(/^Suchen nach Name, Tag/);
  await expect(async () => {
    await search.fill(stem);
    await expect(search).toHaveValue(stem);
    await expect(page.locator(".photo-tile").first()).toBeVisible({ timeout: 10_000 });
    await expect(page.locator(".photo-tile").filter({ hasNotText: "zzz" })).not.toHaveCount(0);
    await expect(search).toHaveValue(stem);
  }).toPass({ timeout: 90_000 });
  // Bis die ganze Liste steht (Höhe der Seite stabil)
  await expect.poll(async () => page.evaluate(() => document.documentElement.scrollHeight), { timeout: 30_000 }).toBeGreaterThan(page.viewportSize()!.height * 2);
  await page.waitForTimeout(800);
}

/** Vorschau-Knopf einer Kachel, die vollständig im Viewport liegt (möglichst mittig). */
async function visibleTile(page: Page): Promise<{ preview: Locator; name: string }> {
  // Die Zeitleiste ist virtualisiert: nach einem Scrollen bzw. Schliessen der Ansicht rendern die Zeilen
  // im Viewport erst im nächsten Frame - bis dahin gibt es keine vollständig sichtbare Kachel (CI #791).
  let name = "";
  await expect.poll(async () => (name = await centeredTileName(page)), { timeout: 15_000 }).not.toBe("");
  return { preview: tileFor(page, name), name };
}

async function centeredTileName(page: Page): Promise<string> {
  return page.evaluate(() => {
    const height = window.innerHeight;
    const tiles = [...document.querySelectorAll<HTMLElement>(".photo-tile")].filter((tile) => {
      const rect = tile.querySelector(".photo-tile-preview")!.getBoundingClientRect();
      return rect.top > 120 && rect.bottom < height - 40 && rect.height > 0;
    });
    tiles.sort((a, b) => Math.abs(a.getBoundingClientRect().top - height / 2) - Math.abs(b.getBoundingClientRect().top - height / 2));
    const label = tiles[0]?.querySelector(".photo-tile-select")?.getAttribute("aria-label") ?? "";
    return label.replace(/ auswählen$/, "");
  });
}

function tileFor(page: Page, name: string): Locator {
  return page.locator(".photo-tile", { has: page.getByRole("checkbox", { name: `${name} auswählen`, exact: true }) }).locator(".photo-tile-preview");
}

const scrollY = (page: Page) => page.evaluate(() => window.scrollY);

test("Foto-Ansicht schliessen: Scrollposition bleibt, nach Blättern ist die letzte Kachel sichtbar und fokussiert", async ({ page, request }) => {
  test.setTimeout(420_000);
  const stem = `pvscroll${Math.random().toString(36).slice(2, 9)}`;
  const ids = await uploadMany(request, stem);
  try {
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
      await page.goto("/photos");
      // Klassische Scrollleiste wie unter Windows/Linux (Headless-Chromium blendet sie sonst aus):
      // beim Öffnen fällt sie weg - genau das verschob die Galerie.
      await page.addStyleTag({ content: "::-webkit-scrollbar { width: 15px; } ::-webkit-scrollbar-thumb { background: gray; }" });
      await showOwnPhotos(page, stem);
      const max = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
      await page.evaluate((y) => window.scrollTo(0, y), Math.round(max * 0.45));
      await page.waitForTimeout(600);

      // 1) Öffnen, ohne Blättern mit Esc schliessen: gleiche Position (±2 px), Fokus auf der Kachel
      for (const close of ["Escape", "button"] as const) {
        const before = await scrollY(page);
        const { preview, name } = await visibleTile(page);
        await preview.click();
        await expect(page.getByRole("dialog", { name })).toBeVisible();
        await page.waitForTimeout(500);
        if (close === "Escape") await page.keyboard.press("Escape");
        else await page.getByRole("dialog", { name }).getByRole("button", { name: "Schliessen" }).first().click();
        await expect(page.getByRole("dialog")).toHaveCount(0);
        await page.waitForTimeout(500);
        const after = await scrollY(page);
        expect(Math.abs(after - before), `${width}px/${close}: vorher ${before}, nachher ${after}`).toBeLessThanOrEqual(2);
        await expect(preview).toBeFocused();
      }

      // 2) Öffnen, mehrere Fotos weiterblättern, Esc: Kachel des letzten Fotos sichtbar + fokussiert
      const { preview } = await visibleTile(page);
      await preview.click();
      const dialog = page.getByRole("dialog").first();
      await expect(dialog).toBeVisible();
      for (let step = 0; step < 14; step++) {
        await page.keyboard.press("ArrowRight");
        await page.waitForTimeout(60);
      }
      await page.waitForTimeout(400);
      const lastName = (await dialog.getAttribute("aria-label")) ?? "";
      await page.keyboard.press("Escape");
      await expect(page.getByRole("dialog")).toHaveCount(0);
      await page.waitForTimeout(500);
      const last = tileFor(page, lastName);
      await expect(last).toBeFocused();
      await expect(last).toBeInViewport({ ratio: 1 });

      // 3) Zurückblättern auf ein Foto, das schon sichtbar war: Position bleibt
      const before = await scrollY(page);
      await last.press("Enter");
      await expect(page.getByRole("dialog")).toBeVisible();
      await page.keyboard.press("ArrowLeft");
      await page.waitForTimeout(300);
      const previousName = (await page.getByRole("dialog").first().getAttribute("aria-label")) ?? "";
      const previousVisible = await tileFor(page, previousName).evaluate((element) => {
        const rect = element.getBoundingClientRect();
        return rect.top >= 0 && rect.bottom <= window.innerHeight;
      }).catch(() => false);
      await page.keyboard.press("Escape");
      await expect(page.getByRole("dialog")).toHaveCount(0);
      await page.waitForTimeout(500);
      await expect(tileFor(page, previousName)).toBeFocused();
      if (previousVisible) expect(Math.abs((await scrollY(page)) - before)).toBeLessThanOrEqual(2);
      await page.screenshot({ path: test.info().outputPath(`viewer-scroll-${width}.png`) });
    }
  } finally {
    await request.post("/api/files/bulk-delete", { data: { file_ids: ids } }).catch(() => {});
  }
});
