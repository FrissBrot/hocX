import { expect, test } from "@playwright/test";

import { authFiles } from "./auth";
import { messages, setCard, setMode, setupState, shoot } from "./setup-page";

// Bestandsverein (Modus «card», Plan §6): kein Assistent, nur die Karte für Admins mit Links direkt
// auf die Seiten der Funktionen; Mitglieder ohne MFA-Pflicht sehen keine Karte (Entscheid E9).
test.describe("Einrichtung im Bestandsverein", () => {
  test.describe("Admin", () => {
    test.use({ storageState: authFiles.admin });

    for (const width of [1440, 390]) {
      test(`Karte statt Assistent (${width} px)`, async ({ page }) => {
        test.setTimeout(90_000);
        await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
        await page.goto("/");
        const status = await setMode(page.request, "card");
        test.skip(status !== 200, "E2E-Mandant ist im Assistenten ohne angenommenen AVV");
        await setCard(page.request, false);
        const state = await setupState(page.request);
        test.skip(!state.card.visible, "keine offenen Schritte im E2E-Mandanten");

        const so = await messages(page, "setupOverview");
        await page.goto("/");
        await expect(page).toHaveURL(/\/$/);
        const card = page.getByRole("region", { name: so.card.titleAdmin });
        await expect(card).toBeVisible({ timeout: 30_000 });
        const links = card.getByRole("link", { name: new RegExp(`^${so.card.doNow}:`) });
        expect(await links.count()).toBeGreaterThan(0);
        for (const href of await links.evaluateAll((items) => items.map((item) => item.getAttribute("href")))) {
          expect(href).not.toMatch(/^\/setup/);
        }
        await shoot(page, "karte", width);

        // Ausblenden per Tastatur mit Rückfrage, danach wieder einblenden (API)
        await card.getByRole("button", { name: so.card.hide }).focus();
        await page.keyboard.press("Enter");
        const confirm = page.getByRole("alertdialog");
        await confirm.getByRole("button", { name: so.card.hide }).focus();
        await page.keyboard.press("Enter");
        await expect(card).toHaveCount(0);
        await setCard(page.request, false);
      });
    }
  });

  test.describe("Mitglied", () => {
    test.use({ storageState: authFiles.writer });

    test("sieht ohne MFA-Pflicht keine Karte", async ({ page }) => {
      await page.goto("/");
      const state = await setupState(page.request);
      test.skip(state.mode !== "card", "Mandant nicht im Kartenmodus");
      const so = await messages(page, "setupOverview");
      if (!state.card.visible) {
        await expect(page.getByRole("heading", { name: so.card.titleAdmin })).toHaveCount(0);
        await expect(page.locator(".setup-card")).toHaveCount(0);
      }
    });
  });
});
