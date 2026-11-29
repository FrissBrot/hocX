import { expect, test } from "@playwright/test";

import { confirmTenantStepUp } from "./step-up";

// Claude-Zugriff 1.8 (MCP-Connector, nur lesend): Oberfläche Verein, Person und Zustimmung.
//
// FIXME: Alle Tests sind test.fixme, bis das Backend (Branch feat/claude-connector-1.8) im selben
// Stand wie dieser Frontend-Branch liegt und der E2E-Stack das Feature `claude_access` für den
// Demo-Mandanten bucht sowie den globalen Notschalter einschaltet (Standard aus). Dann:
// - fixme entfernen, Feature/Schalter im Seed oder per Admin-API vor dem Lauf setzen,
// - Mandantenweite Einstellungen umschalten wie feature-gating.spec.ts (eigenes Projekt, damit
//   kein paralleler Spec denselben Mandanten-Schalter sieht).
// Der Schein-OAuth-Client (Plan Paket 14) fehlt noch; die Zustimmungsseite wird hier nur bis zur
// Anzeige der Anfrage geprüft.

const ADMIN_EMAIL = process.env.E2E_USER_EMAIL ?? "admin@hocx.local";

test.describe("Claude-Zugriff", () => {
  test.fixme("Verein schaltet frei, Person verbindet per Tastatur", async ({ page }) => {
    // Verein: Mandant-Einstellungen › Claude-Zugriff
    await confirmTenantStepUp(page.request, ADMIN_EMAIL);
    await page.goto("/tenant-settings/claude");
    await expect(page.getByRole("heading", { name: "Claude-Zugriff", level: 1 })).toBeVisible();
    await page.getByRole("switch", { name: /Claude-Zugriff erlauben/ }).check();
    await page.getByRole("checkbox", { name: /Protokolle/ }).check();
    await page.getByRole("button", { name: "Speichern" }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: "Erlauben" }).click();
    await expect(page.getByText("Einstellungen gespeichert")).toBeVisible();

    // sich selbst freischalten (Modus «nur ausgewählte»)
    const row = page.getByRole("row").filter({ hasText: ADMIN_EMAIL }).first();
    await row.getByRole("combobox").selectOption("allowed");

    // Person: Verknüpfungen › Claude verbinden, nur Tastatur
    await page.goto("/connections");
    const connect = page.getByRole("button", { name: "Claude verbinden" });
    await connect.focus();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog", { name: "Claude verbinden" });
    await expect(dialog).toBeVisible();
    await page.keyboard.type("E2E Vorstand");
    await page.keyboard.press("Enter");
    await expect(dialog.getByRole("heading", { name: "Bereiche" })).toBeFocused();
    await page.keyboard.press("Tab");
    await page.keyboard.press("Space");
    await dialog.getByRole("button", { name: "Weiter" }).press("Enter");
    await expect(dialog.getByRole("switch", { name: /Personennamen ausblenden/ })).toBeChecked();
    await dialog.getByRole("button", { name: "Weiter" }).press("Enter");
    await expect(dialog.getByText("Was Claude sehen würde")).toBeVisible();
    await dialog.getByRole("checkbox", { name: /gebe diese Daten/ }).press("Space");
    await dialog.getByRole("button", { name: "Verbindung anlegen" }).press("Enter");
    await expect(dialog.getByRole("heading", { name: "Jetzt in Claude verbinden" })).toBeVisible();
    await expect(dialog.getByRole("button", { name: /\/mcp$/ })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByText("Bereit zum Verbinden").first()).toBeVisible();

    // Verein sieht die Verbindung ohne Objekt-IDs und widerruft
    await page.goto("/tenant-settings/claude");
    const connection = page.getByRole("row").filter({ hasText: "E2E Vorstand" });
    await connection.getByRole("button", { name: "Widerrufen" }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: "Widerrufen" }).click();
    await expect(connection.getByText("Widerrufen").first()).toBeVisible();
  });

  test.fixme("Zugangslinks zeigen Claude-Verbindungen im eigenen Reiter", async ({ page }) => {
    await page.goto("/tenant-settings/links");
    await page.getByRole("tab", { name: /Claude/ }).click();
    await expect(page.getByText(/Claude-Verbindung/).first()).toBeVisible();
  });

  test.fixme("Zustimmungsseite ohne gültige Anfrage", async ({ page }) => {
    await page.goto("/claude-connect#request=e2e_unknown_request");
    await expect(page.getByRole("heading", { name: "Claude mit hocX verbinden" })).toBeFocused();
    await expect(page.getByText(/abgelaufen oder wurde schon verwendet/)).toBeVisible();
    await expect(page.getByRole("link", { name: "Zu den Verknüpfungen" })).toBeVisible();
  });
});
