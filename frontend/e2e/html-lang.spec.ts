import { test, expect } from "@playwright/test";
import { authFiles } from "./auth";

// Rechtschreibprüfung in UI-Sprache: <html lang> ist die Schweizer Variante (i18n/locales.json
// «htmlLang»), Eingabefelder erben sie; das Document-Studio-Canvas behält die Dokumentsprache.
test.use({ storageState: authFiles.admin });

test("html lang ist de-CH bei deutscher Oberfläche", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("lang", "de-CH");
  await page.goto("/login");
  await expect(page.locator("html")).toHaveAttribute("lang", "de-CH");
});
