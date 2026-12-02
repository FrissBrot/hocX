import { expect, test, type Page } from "@playwright/test";

import { renderPdf } from "./render-pdf";

// Termine › Export (1.11): Der Export-Dialog übernimmt die Filter der Terminseite, zählt passende
// Termine live und schickt den Filter als export_filter mit - PDF, CSV und Kalender enthalten nur
// die gefilterten Termine. Tastaturschritt in der Zeitraum-Schiene, Screenshots Light/Dark 1440/390.

async function shot(page: Page, name: string) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    // Farbübergänge (--dur-*) abklingen lassen, sonst zeigt das Bild Zwischenfarben
    await page.waitForTimeout(500);
    await page.screenshot({ path: `test-results/event-export-${name}-${theme}-${page.viewportSize()?.width}.png` });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
}

for (const width of [1440, 390]) {
  test(`Termine filtern und gefiltert exportieren (${width} px)`, async ({ page }) => {
    test.setTimeout(240_000);
    await page.setViewportSize({ width, height: width > 900 ? 1000 : 844 });
    const suffix = `${width}-${Date.now()}`;
    const tag = `E2E-Export-${suffix}`;
    const year = new Date().getFullYear() + 1;
    const created: string[] = [];
    try {
      for (const [title, eventTag, day] of [
        [`E2E Lager ${suffix}`, tag, `${year}-07-04`],
        [`E2E Andere ${suffix}`, `E2E-Anderes-${suffix}`, `${year}-07-05`],
      ]) {
        const response = await page.request.post("/api/events", { data: { title, tag: eventTag, event_date: day } });
        expect(response.ok(), await response.text()).toBeTruthy();
        created.push((await response.json()).id);
      }

      await page.goto("/events");
      // Seitenfilter: Tag in der Seitenleiste (Desktop) bzw. als Chip (mobil, 390 px)
      if (width > 900) await page.getByRole("button", { name: new RegExp(`^${tag}`) }).click();
      else await page.getByRole("button", { name: tag, exact: true }).click();

      const dialog = page.getByRole("dialog", { name: "Dokument exportieren" });
      const exportButton = width > 900 ? page.getByRole("button", { name: /^Export(ieren)?$/ }).first() : page.getByRole("button", { name: "Termine exportieren" });
      await expect(async () => {
        if (!(await dialog.isVisible())) await exportButton.click({ timeout: 5_000 });
        await expect(dialog.getByRole("heading", { name: "Welche Termine?" })).toBeVisible({ timeout: 30_000 });
      }).toPass({ timeout: 90_000 });

      const count = dialog.getByTestId("event-export-count");
      await expect(count).toHaveText("1 von 1 ausgewählt", { timeout: 30_000 });
      await expect(dialog.getByText(`E2E Lager ${suffix}`)).toBeVisible();
      await expect(dialog.getByText(`E2E Andere ${suffix}`)).toBeHidden();

      // Tastatur: Zeitraum-Schiene per Pfeil bedienen und auf «Kommende» stellen (Termine liegen in der Zukunft)
      const rangeGroup = dialog.getByRole("group", { name: "Zeitraum" });
      await rangeGroup.getByRole("tab", { selected: true }).focus();
      await page.keyboard.press("Home");
      await expect(rangeGroup.getByRole("tab", { name: /^Alle/ })).toHaveAttribute("aria-selected", "true");
      await page.keyboard.press("ArrowRight");
      await expect(rangeGroup.getByRole("tab", { name: /^Kommende/ })).toHaveAttribute("aria-selected", "true");
      await expect(count).toHaveText("1 von 1 ausgewählt");
      await shot(page, "dialog");

      // Gesendeter Filter = der Filter der nächsten Vorschau
      const previewRequest = page.waitForRequest((request) => request.url().includes("/api/documents/preview") && request.method() === "POST", { timeout: 60_000 });
      // Tastatur: Leertaste schaltet «Abgesagte Termine mitnehmen» aus (keiner der Termine ist abgesagt)
      await dialog.getByRole("checkbox", { name: "Abgesagte Termine mitnehmen" }).press("Space");
      const params = (await previewRequest).postDataJSON().params;
      expect(params.export_filter).toMatchObject({ range: "upcoming", tags: [tag], include_cancelled: false });
      await expect(count).toHaveText("1 von 1 ausgewählt");

      // CSV (bewusst unverschlüsselt, aus der Tabellenvorlage) und Kalender: nur der gefilterte Termin
      const templates = await (await page.request.get("/api/document-templates?document_type=events")).json();
      const table = (templates as { id: string; system_key: string | null; source_system_key: string | null }[]).find(
        (item) => item.system_key === "events_table" || item.source_system_key === "events_table"
      );
      expect(table, "Tabellenvorlage für Termine").toBeTruthy();
      for (const format of ["csv", "ics"] as const) {
        const response = await page.request.post("/api/documents/export", {
          data: { document_type: "events", format, encrypt: false, params, template_id: table!.id },
        });
        expect(response.ok(), await response.text()).toBeTruthy();
        const text = await response.text();
        expect(text).toContain(`E2E Lager ${suffix}`);
        expect(text).not.toContain(`E2E Andere ${suffix}`);
      }
      // PDF wird mit demselben Filter erstellt (Inhalt prüft der Backend-Test über die Blöcke)
      const metadata = await renderPdf(page.request, { document_type: "events", params });
      const pdf = await page.request.get(metadata.content_url);
      expect((await pdf.body()).subarray(0, 5).toString()).toBe("%PDF-");

      // Ungültiger Filter: 422
      const invalid = await page.request.post("/api/documents/export", { data: { document_type: "events", format: "ics", params: { export_filter: { range: "bald" } } } });
      expect(invalid.status()).toBe(422);

      await page.keyboard.press("Escape");
      await expect(dialog).toBeHidden();
    } finally {
      for (const id of created) await page.request.delete(`/api/events/${id}`);
    }
  });
}
