import { test, expect, type APIRequestContext, type Page } from "@playwright/test";

import { authFiles } from "./auth";
import { shootCloud } from "./cloud-shots";

// Datei-Import aus Google Drive, Option «PDF statt Office-Format» (1.7, Migration 0293) mit dem
// nachgebauten Google des E2E-Stacks (wie cloud-import-google.spec.ts). Standard bleibt DOCX/XLSX/PPTX;
// gewählt wird in den Grundeinstellungen (Schritt «Regeln & Vorschau»), nur bei Google Drive. Screenshots hell/dunkel 1440/390 px.
test.use({ storageState: authFiles.admin });

const OPEN = ["draft", "listing", "ready", "queued", "running", "needs_reauth"];

async function cancelOpenImports(api: APIRequestContext) {
  const jobs = (await (await api.get("/api/cloud-import/jobs")).json()) as { id: string; status: string }[];
  for (const job of jobs.filter((entry) => OPEN.includes(entry.status))) {
    await api.post(`/api/cloud-import/jobs/${job.id}/cancel`);
  }
  await expect
    .poll(async () => ((await (await api.get("/api/cloud-import/jobs")).json()) as { status: string }[]).some((job) => job.status === "cancel_requested"), { timeout: 60_000 })
    .toBe(false);
}

async function shoot(page: Page, name: string, options: { inPlace?: boolean } = {}) {
  await shootCloud(page, "cloud-google-pdf", name, options);
}

test("Google Drive: Google-Dokumente als PDF importieren", async ({ page, request }) => {
  test.setTimeout(300_000);
  await cancelOpenImports(request);
  await page.goto("/files/import");
  await expect(page.getByRole("heading", { name: "Dateien importieren" })).toBeVisible();

  // Im Schritt «Quelle» gibt es die Auswahl nicht mehr; der Auftrag entsteht mit dem Standard
  await page.getByRole("radio", { name: /Google Drive/ }).click();
  await expect(page.getByLabel("Google-Dokumente umwandeln in")).toHaveCount(0);
  await page.getByRole("button", { name: /^Weiter mit / }).click();

  await expect(page.getByRole("heading", { name: "Mit Google Drive verbinden" })).toBeVisible();
  const openJob = async () =>
    ((await (await request.get("/api/cloud-import/jobs")).json()) as { source: string; status: string; google_export_format: string }[])
      .find((entry) => entry.source === "google_drive" && OPEN.includes(entry.status));
  expect((await openJob())?.google_export_format).toBe("office");

  await page.getByRole("button", { name: "Bei Google Drive anmelden" }).click();
  await expect(page.getByRole("heading", { name: /Test-Anmeldung/ })).toBeVisible();
  await page.locator('button[data-scenario="anna"]').click();
  await page.waitForURL(/\/files\/import/);
  await expect(page.getByText("Verbunden als anna@verein.test", { exact: true })).toBeVisible({ timeout: 30_000 });

  await page.getByRole("button", { name: "In Google Drive auswählen" }).click();
  const dialog = page.getByRole("dialog", { name: "Google Picker (Test)" });
  await expect(dialog).toBeVisible({ timeout: 30_000 });
  for (const name of ["Protokoll GV", "Budget 2026", "Statuten.pdf"]) {
    await dialog.getByLabel(name).check();
  }
  await dialog.getByRole("button", { name: "Select" }).click();

  await page.waitForURL(/\/files\/import\?job=/);
  const start = page.getByRole("button", { name: "Import starten" });
  await expect(start).toBeVisible({ timeout: 120_000 });

  // Grundeinstellungen im Schritt «Regeln & Vorschau»: per Tastatur bedienbar, Standard Office-Format.
  // Die Wahl geht mit der nächsten Vorschau an den Server; die Vorschau zeigt danach die PDF-Namen.
  const format = page.getByLabel("Google-Dokumente umwandeln in");
  await expect(format).toHaveValue("office");
  await format.focus();
  await format.selectOption("pdf");
  await expect(format).toHaveValue("pdf");
  await expect.poll(async () => (await openJob())?.google_export_format, { timeout: 30_000 }).toBe("pdf");
  await expect(page.getByText("Protokoll GV.pdf")).toBeVisible({ timeout: 30_000 });
  await shoot(page, "01-option-pdf", { inPlace: true });
  await expect(start).toBeEnabled({ timeout: 30_000 });
  await start.click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Import starten" }).click();
  await expect(page.getByText(/Import abgeschlossen/)).toBeVisible({ timeout: 240_000 });
  await expect(page.getByRole("link", { name: "Protokoll GV.pdf" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Budget 2026.pdf" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Statuten.pdf" })).toBeVisible();
  await expect(page.getByRole("link", { name: /\.docx$/ })).toHaveCount(0);
  await shoot(page, "02-report-pdf");
});
