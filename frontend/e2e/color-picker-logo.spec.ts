import { expect, test, type Page } from "@playwright/test";

// Farbwahl 1.13: Logo im Assistenten hochladen → Farbvorschläge «Aus eurem Logo» im Schritt
// «Erscheinungsbild» (Chips und im Popover von «Eigene Farbe») → Vorschlag per Tastatur wählen →
// Hex-Wert gesetzt. Pipette nur, wo der Browser die EyeDropper-API hat; «Farbe aus dem Logo
// wählen» überall. Das Erscheinungsbild wird nicht gespeichert (Demo-Brand bleibt unverändert);
// das Logo bleibt im Demo-Verein (keine Spec prüft ein leeres Logo).
// Screenshots Light/Dark bei 1440 und 390 px unter test-results/color-picker-logo-*.png.

const PURPLE = "#6B2D8F"; // design-ok: Testlogo, kein Vorgabe-Chip (Daten)
const YELLOW = "#F5D90A"; // design-ok: Testlogo, wenig Kontrast zu Weiss (Daten)

/** PNG-Testlogo im Browser zeichnen: Weiss, links Violett, rechts Gelb. */
async function logoPng(page: Page): Promise<Buffer> {
  const dataUrl = await page.evaluate(
    ([purple, yellow]) => {
      const canvas = document.createElement("canvas");
      canvas.width = 160;
      canvas.height = 80;
      const context = canvas.getContext("2d")!;
      context.fillStyle = "#FFFFFF"; // design-ok: Testlogo (Daten)
      context.fillRect(0, 0, 160, 80);
      context.fillStyle = purple;
      context.fillRect(8, 8, 90, 64);
      context.fillStyle = yellow;
      context.fillRect(104, 8, 48, 64);
      return canvas.toDataURL("image/png");
    },
    [PURPLE, YELLOW]
  );
  return Buffer.from(dataUrl.split(",")[1], "base64");
}

async function openBrandStep(page: Page) {
  await page.goto("/setup?step=brand");
  await expect(page.getByRole("heading", { level: 1, name: "Erscheinungsbild", exact: true })).toBeVisible();
  await expect(page.locator("#setup-step-form button[type=submit]")).toBeEnabled();
}

test.describe.configure({ mode: "serial" });

test("Logo hochladen, Vorschlag aus dem Logo per Tastatur wählen", async ({ browser }) => {
  test.setTimeout(120_000);
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, storageState: "e2e/.auth/admin.json" });
  const page = await context.newPage();
  try {
    // ── Organisation: Logo hochladen und mit «Speichern und weiter» speichern ──
    await page.goto("/setup?step=profil");
    await expect(page.getByRole("heading", { level: 1, name: "Organisation", exact: true })).toBeVisible();
    await page.locator('input[type="file"]').first().setInputFiles({ name: "logo.png", mimeType: "image/png", buffer: await logoPng(page) });
    const patched = page.waitForResponse((response) => /\/api\/tenants\/[^/]+$/.test(new URL(response.url()).pathname) && response.request().method() === "PATCH");
    await page.getByRole("button", { name: /Speichern und weiter|Weiter/ }).click();
    const tenant: { profile_image_url: string | null } = await (await patched).json();
    expect(tenant.profile_image_url).toBeTruthy();

    // ── Erscheinungsbild: Chips «Aus eurem Logo» ──
    await openBrandStep(page);
    const logoGroup = page.getByRole("group", { name: "Aus eurem Logo" });
    const purpleChip = logoGroup.getByRole("radio", { name: `Logofarbe ${PURPLE}`, exact: true });
    await expect(purpleChip).toBeVisible();
    // Gelb ist als Hauptfarbe zu hell: gekennzeichnet
    await expect(logoGroup.getByRole("radio", { name: `Logofarbe ${YELLOW}, wenig Kontrast zu Weiss` })).toBeVisible();

    // Tastatur: Vorschlag wählen → Hex im Farbfeld «Eigene Farbe»
    await purpleChip.focus();
    await page.keyboard.press("Space");
    await expect(purpleChip).toBeChecked();
    const custom = page.getByRole("button", { name: "Eigene Farbe" });
    await expect(custom).toHaveAttribute("title", PURPLE);

    // Zu heller Vorschlag: Hinweis mit abgedunkelter Variante
    await logoGroup.getByRole("radio", { name: /Logofarbe #F5D90A/ }).focus();
    await page.keyboard.press("Space");
    const hint = page.getByRole("status").filter({ hasText: "Wenig Kontrast zu Weiss" });
    await expect(hint).toBeVisible();
    await hint.getByRole("button", { name: /Abgedunkelt verwenden/ }).click();
    await expect(hint).toHaveCount(0);
    await expect(custom).not.toHaveAttribute("title", YELLOW);

    // ── Popover «Eigene Farbe»: Abschnitt «Aus eurem Logo», Pipette je nach Browser ──
    await custom.focus();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog", { name: "Eigene Farbe" });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole("group", { name: "Aus eurem Logo" })).toBeVisible();
    const eyeDropperSupported = await page.evaluate(() => "EyeDropper" in window);
    await expect(dialog.getByRole("button", { name: "Farbe vom Bildschirm aufnehmen" })).toHaveCount(eyeDropperSupported ? 1 : 0);
    await dialog.getByRole("button", { name: `Logofarbe ${PURPLE}` }).click();
    await expect(dialog.getByLabel("Hex-Wert")).toHaveValue(PURPLE);

    // Farbe aus dem Logo aufnehmen: Pfeiltasten + Enter, Escape bricht ab
    await dialog.getByRole("button", { name: "Farbe aus dem Logo wählen" }).click();
    const area = dialog.getByRole("group", { name: "Farbe aus dem Logo wählen" });
    await expect(area).toBeFocused();
    await page.screenshot({ path: "test-results/color-picker-logo-popover-light-1440.png" });
    await page.keyboard.press("Escape");
    await expect(area).toHaveCount(0);
    await expect(dialog).toBeVisible();
    await expect(dialog.getByLabel("Hex-Wert")).toHaveValue(PURPLE);
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(custom).toBeFocused();
  } finally {
    await context.close();
  }
});

for (const theme of ["light", "dark"] as const) {
  for (const width of [1440, 390]) {
    test(`Screenshots Farbwahl aus dem Logo (${theme}, ${width})`, async ({ browser }) => {
      const context = await browser.newContext({ colorScheme: theme, viewport: { width, height: width === 390 ? 844 : 1000 }, storageState: "e2e/.auth/admin.json" });
      const page = await context.newPage();
      try {
        await openBrandStep(page);
        await expect(page.getByRole("group", { name: "Aus eurem Logo" })).toBeVisible();
        await page.screenshot({ path: `test-results/color-picker-logo-step-${theme}-${width}.png`, fullPage: true });
        await page.getByRole("button", { name: "Eigene Farbe" }).click();
        const dialog = page.getByRole("dialog", { name: "Eigene Farbe" });
        await expect(dialog.getByRole("group", { name: "Aus eurem Logo" })).toBeVisible();
        await dialog.getByRole("button", { name: "Farbe aus dem Logo wählen" }).click();
        await expect(dialog.getByRole("group", { name: "Farbe aus dem Logo wählen" })).toBeVisible();
        // Popover passt in 390 px ohne waagrechtes Scrollen
        const box = await dialog.boundingBox();
        expect(box!.x).toBeGreaterThanOrEqual(0);
        expect(box!.x + box!.width).toBeLessThanOrEqual(width);
        await page.screenshot({ path: `test-results/color-picker-logo-popover-${theme}-${width}.png` });
      } finally {
        await context.close();
      }
    });
  }
}
