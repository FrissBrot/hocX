import { test, expect } from "@playwright/test";
import { authFiles } from "./auth";

// Admin-Handaktionen 1.10 (Plan Admin-Panel §6.1-6.5): interne Notizen, Auswahl und Vorschau der
// Sammelaktionen, Fehlergruppen mit Status, Domains «Alle prüfen». Ausführungen mit Passkey
// (Plan ändern, Mitteilung senden, Forderungen, Job ausführen) prüft pytest
// (tests/test_admin_actions.py) - ein echter Versand würde in diesem Stack Mails an alle Vereine
// planen und andere Specs stören.

test.describe("Admin-Handaktionen 1.10", () => {
  test.use({ storageState: authFiles.platformAdmin });
  test.setTimeout(180_000);

  test("Interne Notiz per Tastatur anlegen und wieder löschen", async ({ page }) => {
    const tenants = await (await page.request.get("/api/admin/tenants?limit=1&offset=0")).json();
    const tenant = tenants.items[0] as { id: string; name: string };
    await page.goto(`/admin/tenants/${tenant.id}`);
    const section = page.getByRole("region", { name: "Interne Notizen" });
    await expect(section).toBeVisible({ timeout: 60_000 });

    // Tastatur: Knopf fokussieren, Enter öffnet den Dialog, Text tippen, Enter im Formular speichert nicht (Textfeld) - Tab zum Speichern
    const add = section.getByRole("button", { name: "Notiz hinzufügen" });
    await add.focus();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog", { name: "Notiz hinzufügen" });
    await expect(dialog).toBeVisible();
    const text = `E2E-Notiz ${Date.now()}`;
    await dialog.getByRole("textbox", { name: "Notiz" }).fill(text);
    await dialog.getByRole("button", { name: "Speichern" }).focus();
    await page.keyboard.press("Enter");
    await expect(dialog).toHaveCount(0);
    await expect(section.getByText(text)).toBeVisible();

    const note = section.locator("li").filter({ hasText: text });
    await note.getByRole("button", { name: /Aktionen für die Notiz/ }).click();
    await page.getByRole("menuitem", { name: "Löschen" }).click();
    await page.getByRole("button", { name: "Löschen" }).last().click();
    await expect(section.getByText(text)).toHaveCount(0);
  });

  test("Mandanten per Leertaste auswählen, Mitteilung nur in der Vorschau", async ({ page }) => {
    await page.goto("/admin/tenants");
    const firstRow = page.getByRole("checkbox", { name: /auswählen$/ }).nth(1);
    await expect(firstRow).toBeVisible({ timeout: 60_000 });
    await firstRow.focus();
    await page.keyboard.press("Space");
    await expect(firstRow).toBeChecked();
    const bar = page.getByRole("region", { name: "Sammelaktionen" });
    await expect(bar.getByText("1 ausgewählt")).toBeVisible();

    await bar.getByRole("button", { name: "E-Mail an Admins" }).click();
    const dialog = page.getByRole("dialog", { name: "Mitteilung an die Admins der Organisationen" });
    await dialog.getByRole("textbox", { name: "Betreff" }).fill("Wartung am Samstag");
    await dialog.getByRole("textbox", { name: "Text" }).fill("Kurzer Unterbruch ab 22 Uhr.");
    await dialog.getByRole("button", { name: "Vorschau" }).click();
    await expect(dialog.getByText("So sieht die E-Mail aus")).toBeVisible();
    await expect(dialog.getByText(/Wartung am Samstag/).first()).toBeVisible();
    // Nicht senden: Abbrechen schliesst ohne Versand
    await dialog.getByRole("button", { name: "Abbrechen" }).click();
    await expect(dialog).toHaveCount(0);

    await bar.getByRole("button", { name: "Auswahl aufheben" }).click();
    await expect(bar).toHaveCount(0);
  });

  test("Fehlergruppen mit Status und Domains-Prüfung erscheinen", async ({ page }) => {
    await page.goto("/admin/error-logs");
    await expect(page.getByText("Gruppen offen")).toBeVisible({ timeout: 60_000 });
    await page.getByRole("tab", { name: "Gruppiert" }).click();
    await expect(page.getByRole("tab", { name: "Offen" })).toHaveAttribute("aria-selected", "true");
    await expect(page.getByText(/Application error|MISSING_MESSAGE/)).toHaveCount(0);

    await page.goto("/admin/domains");
    await expect(page.getByRole("button", { name: "Alle prüfen" })).toBeVisible({ timeout: 60_000 });

    // Nur Jobs mit manual=True lassen sich anstossen; ohne Passkey lehnt das Backend ab
    const denied = await page.request.post("/api/admin/jobs/metrics_rollup/run");
    expect(denied.status()).toBe(403);
  });
});
