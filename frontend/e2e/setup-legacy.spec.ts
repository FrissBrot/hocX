import { expect, test } from "@playwright/test";

import { authFiles } from "./auth";
import { messages, setupState } from "./setup-page";

// Bestandsverein (Modus «card», Plan §6): kein Assistent, nur die Karte für Admins mit Links direkt
// auf die Seiten der Funktionen (Admin-Teil in setup-settings.spec.ts); Mitglieder ohne
// MFA-Pflicht sehen keine Karte (Entscheid E9).
test.describe("Einrichtung im Bestandsverein", () => {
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
