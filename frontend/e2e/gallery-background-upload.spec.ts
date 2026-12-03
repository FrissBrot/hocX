import { test, expect, type Page } from "@playwright/test";
import fs from "node:fs/promises";
import path from "node:path";
import { authFiles } from "./auth";
import { uniquePng } from "./unique-fixture";

// Galerie-Upload im Hintergrund (1.12): Upload starten, ✕ → Rückfrage (Tastatur, Standard «Im
// Hintergrund weiter»), Seite wechseln, Fortschritt in der globalen Anzeige, über die Anzeige
// zurück in den Dialog, fertig → Ergebnis-Toast auf der anderen Seite → «Im Upload-Verlauf
// zuordnen/taggen» → Tag für alle Fotos des Vorgangs nachträglich setzen (Bezug/Tags sind nicht
// mehr im Dialog). Die Übertragung wird per page.route festgehalten, bis die Prüfungen durch sind.
test.use({ storageState: authFiles.admin });

async function png(): Promise<Buffer> {
  return uniquePng(await fs.readFile(path.join("e2e/fixtures/photos/sample.png")));
}

/** Hält POST /api/files/gallery-uploads fest, bis release() aufgerufen wird. */
async function holdTransfer(page: Page): Promise<() => void> {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/files/gallery-uploads", async (route) => {
    if (route.request().method() === "POST") await gate;
    await route.continue();
  });
  return release;
}

test("Galerie-Upload läuft beim Seitenwechsel weiter und endet im Ergebnis", async ({ page, request }) => {
  test.setTimeout(180_000);
  const stamp = Date.now();
  const tag = `bg-${stamp}`;
  const release = await holdTransfer(page);

  await page.goto("/photos");
  await page.getByRole("button", { name: "Bilder hochladen", exact: true }).click();
  const modal = page.getByRole("dialog", { name: "Bilder hochladen" });
  // Kein Bezug und keine Tags mehr im Dialog.
  await expect(modal.getByText("Tags für alle Bilder")).toHaveCount(0);
  await expect(modal.locator(".mini-menu-trigger")).toHaveCount(0);
  const chooser = page.waitForEvent("filechooser");
  await modal.getByText("Bilder hierher ziehen").click();
  await (await chooser).setFiles([
    { name: `a-${stamp}.png`, mimeType: "image/png", buffer: await png() },
    { name: `b-${stamp}.png`, mimeType: "image/png", buffer: await png() },
  ]);
  const opened = page.waitForResponse((r) => r.url().endsWith("/api/upload-jobs") && r.request().method() === "POST");
  await modal.getByRole("button", { name: "2 Bilder hochladen" }).click();
  const jobId = (await (await opened).json()).id as string;
  await expect(modal.getByText(/Der Upload läuft weiter/)).toBeVisible();

  // ✕ → Rückfrage mit Startfokus auf «Im Hintergrund weiter»; Escape lässt alles, wie es ist.
  await modal.getByRole("button", { name: "Schliessen" }).click();
  const question = page.getByRole("alertdialog", { name: "Upload läuft" });
  await expect(question.getByRole("button", { name: "Im Hintergrund weiter" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(question).toBeHidden();
  await expect(modal).toBeVisible();
  // Erneut ✕, Enter auf den Standard: Dialog zu, Upload läuft weiter.
  await modal.getByRole("button", { name: "Schliessen" }).click();
  await expect(question.getByRole("button", { name: "Im Hintergrund weiter" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(modal).toBeHidden();

  // Seitenwechsel innerhalb von hocX (Client-Navigation): Anzeige bleibt mit Fortschritt.
  await page.locator('a[href="/my-tasks"]').first().click();
  await expect(page).toHaveURL(/\/my-tasks/);
  const indicator = page.locator(".bg-upload-indicator-card");
  await expect(indicator).toContainText("Bilder werden hochgeladen");
  await expect(indicator).toContainText(/von 2 übertragen/);

  // Tastatur: Anzeige fokussieren, Enter öffnet den Dialog in der Galerie; Escape blendet ihn
  // während der Übertragung nur aus.
  await indicator.focus();
  await expect(indicator).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/photos$/);
  await expect(modal).toBeVisible();
  await expect(modal.locator(".gallery-upload-file-list")).toContainText(`a-${stamp}.png`);
  await page.keyboard.press("Escape");
  await expect(modal).toBeHidden();
  await page.locator('a[href="/my-tasks"]').first().click();
  await expect(page).toHaveURL(/\/my-tasks/);
  await expect(indicator).toBeVisible();

  // Übertragung freigeben: Verarbeitung, dann Zusammenfassung auch auf der Seite «Meine Aufgaben».
  release();
  const toast = page
    .locator(".app-toast", { has: page.getByRole("button", { name: "Im Upload-Verlauf zuordnen/taggen" }) })
    .filter({ hasText: /2 hochgeladen/ });
  await expect(toast).toBeVisible({ timeout: 90_000 });
  await expect(toast.getByRole("button", { name: "Zur Galerie" })).toBeVisible();
  await toast.getByRole("button", { name: "Im Upload-Verlauf zuordnen/taggen" }).click();
  await expect(page).toHaveURL(new RegExp(`/photos/uploads/${jobId}$`));
  await expect(indicator).toHaveCount(0);

  // Tag nachträglich für alle Fotos des Vorgangs.
  await page.getByRole("checkbox", { name: `a-${stamp}.png auswählen` }).click();
  const bar = page.locator(".photo-bulk-bar");
  await bar.getByRole("button", { name: "Alle dieses Uploads auswählen" }).click();
  await expect(bar.getByText("2 Fotos ausgewählt")).toBeVisible();
  await bar.getByRole("button", { name: "Tags" }).click();
  const tagInput = bar.locator(".photo-bulk-bar-tagging input");
  await tagInput.fill(tag);
  await tagInput.press("Enter");
  await bar.getByRole("button", { name: "Anwenden" }).click();
  await expect(page.getByText("Tags hinzugefügt.")).toBeVisible();

  const ids = (await (await request.get(`/api/upload-jobs/${jobId}/file-ids?only_images=true`)).json()).file_ids as string[];
  expect(ids).toHaveLength(2);
  for (const id of ids) {
    const meta = await (await request.get(`/api/stored-files/${id}/metadata`)).json();
    expect(meta.tags).toContain(tag);
  }

  // «Zuordnen»: Zyklus nachträglich - das Perioden-Album gibt es noch nicht, hocX legt es an.
  const cycleName = `E2E Zyklus ${stamp}`;
  const created = await request.post("/api/cycle-configs", { data: { name: cycleName, name_pattern: `${cycleName} [cy]` } });
  expect(created.ok(), await created.text()).toBeTruthy();
  const cycleConfig = await created.json();
  try {
    await page.getByRole("checkbox", { name: `a-${stamp}.png auswählen` }).click();
    await bar.getByRole("button", { name: "Alle dieses Uploads auswählen" }).click();
    await bar.getByRole("button", { name: "Zuordnen", exact: true }).click();
    const picker = page.getByRole("dialog", { name: "Zuordnen" });
    const trigger = picker.locator(".photo-bulk-bar-album-select .mini-menu-trigger");
    await expect(trigger).toContainText("Ziel wählen", { timeout: 30_000 });
    await expect(trigger).toBeEnabled();
    // Tastatur: Pfeil runter öffnet, Suche tippen, Pfeil runter auf den Treffer (Zeile 0 ist
    // «Ziel wählen…»), Enter wählt
    await trigger.focus();
    await page.keyboard.press("ArrowDown");
    await page.keyboard.type(cycleName);
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("Enter");
    await expect(trigger).toContainText(`Zyklus · ${cycleName}`);
    const assigned = page.waitForResponse((r) => r.url().endsWith("/api/files/bulk-assign-target") && r.request().method() === "POST");
    await picker.getByRole("button", { name: "Zuordnen", exact: true }).click();
    const result = await (await assigned).json();
    expect(result.updated_ids).toHaveLength(2);
    await expect(page.getByText(`2 Fotos zugeordnet: Zyklus · ${cycleName}`)).toBeVisible();
    const albums = (await (await request.get("/api/files/albums")).json()) as { name: string; kind?: string; photo_count?: number }[];
    expect(albums.some((album) => album.name.startsWith(cycleName))).toBeTruthy();
  } finally {
    await request.delete(`/api/cycle-configs/${cycleConfig.id}`).catch(() => undefined);
  }
});

test("Galerie-Upload im Hintergrund: Screenshots Light/Dark 1440/390", async ({ browser }) => {
  test.setTimeout(240_000);
  const dir = "test-results/bg-upload";
  await fs.mkdir(dir, { recursive: true });
  for (const scheme of ["light", "dark"] as const) {
    for (const width of [1440, 390]) {
      const context = await browser.newContext({ storageState: authFiles.admin, colorScheme: scheme, viewport: { width, height: width > 600 ? 900 : 844 } });
      const page = await context.newPage();
      const release = await holdTransfer(page);
      await page.goto("/photos");
      if (width > 600) await page.getByRole("button", { name: "Bilder hochladen", exact: true }).click();
      else await page.locator(".mobile-fab").click();
      const modal = page.getByRole("dialog", { name: "Bilder hochladen" });
      await modal.locator('input[type="file"]').first().setInputFiles([
        { name: `shot-a-${scheme}-${width}.png`, mimeType: "image/png", buffer: await png() },
        { name: `shot-b-${scheme}-${width}.png`, mimeType: "image/png", buffer: await png() },
      ]);
      await modal.getByRole("button", { name: "2 Bilder hochladen" }).click();
      await expect(modal.getByText(/Der Upload läuft weiter/)).toBeVisible();
      await page.screenshot({ path: `${dir}/dialog-${scheme}-${width}.png` });
      await modal.getByRole("button", { name: "Schliessen" }).click();
      await expect(page.getByRole("alertdialog", { name: "Upload läuft" })).toBeVisible();
      await page.screenshot({ path: `${dir}/question-${scheme}-${width}.png` });
      await page.keyboard.press("Enter");
      await expect(page.locator(".bg-upload-indicator-card")).toBeVisible();
      await page.screenshot({ path: `${dir}/indicator-${scheme}-${width}.png` });
      release();
      await expect(page.locator(".app-toast").filter({ hasText: /2 hochgeladen/ })).toBeVisible({ timeout: 90_000 });
      await context.close();
    }
  }
});
