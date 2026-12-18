import { expect, test } from "@playwright/test";

// Mitgliederliste P8 (1.18): server-seitige Tabellenansicht mit Spaltenwahl und «Exportieren».
test("Mitgliederliste: Tabellenansicht mit Spaltenwahl und Export-Knopf", async ({ request, page }) => {
  test.setTimeout(90_000);
  const name = `Tabelle ${Date.now()}`;
  const response = await request.post("/api/participants", {
    data: { display_name: name, email: `table-${Date.now()}@example.invalid` },
  });
  expect(response.ok(), await response.text()).toBeTruthy();

  await page.goto("/participants");
  // In die Tabellenansicht umschalten (Reiter «Tabelle»)
  await page.getByRole("tab", { name: "Tabelle", exact: true }).click();

  // Spaltenwahl öffnen und die Spalte «Eintritt» einschalten
  await page.getByRole("button", { name: "Spalten", exact: true }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByText("Eintritt", { exact: true }).click();
  await dialog.getByRole("button", { name: "Fertig", exact: true }).click();

  // Die angelegte Person erscheint in der Tabelle; «Exportieren» ist vorhanden
  await expect(page.getByText(name, { exact: true }).first()).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Exportieren", exact: true })).toBeVisible();
});
