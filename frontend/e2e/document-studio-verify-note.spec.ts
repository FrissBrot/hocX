import { test, expect } from "@playwright/test";

// Prüfvermerk am Dokumentende (1.16): auf der Arbeitsfläche anklickbar, Optionen gelten für diese
// Vorlage. Nur den Link zeigen (QR-Code aus), per Tastatur; Link oder QR-Code bleibt immer an.

test("Document Studio: automatischer Prüfvermerk ohne QR-Code per Tastatur", async ({ page }) => {
  test.setTimeout(180_000);
  const created = await page.request.post("/api/document-studio/examples/atlas/import", { data: { name: `E2E Prüfvermerk ${Date.now()}` } });
  expect(created.ok()).toBeTruthy();
  const template = await created.json();
  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`/documents/templates/${template.id}`);
    await page.evaluate(() => {
      localStorage.setItem("hocx.documentStudio.mode", "advanced");
      localStorage.removeItem("hocx.documentStudio.panels");
    });
    await page.reload();
    await expect(page.getByRole("main", { name: "Arbeitsfläche" })).toBeVisible({ timeout: 60_000 });

    const note = page.getByRole("button", { name: "Prüfvermerk am Dokumentende – Optionen anzeigen" });
    await note.scrollIntoViewIfNeeded();
    await note.focus();
    await page.keyboard.press("Enter");
    await expect(note).toHaveAttribute("aria-pressed", "true");

    const options = page.getByRole("group", { name: "Optionen des Prüfvermerks" });
    const qr = options.getByRole("checkbox", { name: /^QR-Code anzeigen/ });
    await qr.focus();
    await page.keyboard.press("Space");
    await expect(qr).not.toBeChecked();
    await expect(note.getByText("QR", { exact: true })).toHaveCount(0);
    await expect(options.getByRole("checkbox", { name: /^Link anzeigen/ })).toBeDisabled();
    await page.screenshot({ path: "test-results/studio-verify-note-no-qr-1440.png" });

    // Autosave: die Einstellung steht im Entwurf der Vorlage
    await expect
      .poll(async () => (await (await page.request.get(`/api/document-templates/${template.id}`)).json()).content?.settings?.verify_auto ?? null, { timeout: 20_000 })
      .toEqual({ show_url: null, show_id: null, show_qr: false });
  } finally {
    await page.request.delete(`/api/document-templates/${template.id}`);
  }
});
