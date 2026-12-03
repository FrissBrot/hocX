import { expect, test } from "@playwright/test";

import { authFiles } from "./auth";
import { hideOrgWidget, noPermissionKeys, openHome, resetLayout, shot, texts } from "./dashboard-page";
import { messages, setCard, setMode, setStep, setupState, shoot } from "./setup-page";

// Einstellungen › Einrichtung (1.11): Filter per Pfeiltasten, «Nicht nötig» mit Rückfrage und
// «Doch erledigen» nur per Tastatur, «Diesen Bereich ausblenden» und wieder einblenden.
// Screenshots hell/dunkel bei 1440 und 390 px.
test.use({ storageState: authFiles.admin });

// Bestandsverein (Modus «card», Plan §6): kein Assistent, nur die Karte mit Links direkt auf die
// Seiten der Funktionen. Hier statt in setup-legacy.spec.ts: die Tests ändern Modus, Karte und
// Übersicht-Layout desselben Admins und dürfen nicht parallel in zwei Workern laufen (Dateien laufen
// parallel). Steht das Widget «Organisation» auf der Übersicht, fällt die Karte weg (Entscheid 1.12).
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
    const { w } = await texts(page);
    // Standard «Verwaltung»: Widget «Organisation» zeigt den Einrichtungsstand, keine Karte
    await resetLayout(page, "admin");
    await page.goto("/");
    await expect(page.getByRole("heading", { name: w("org") })).toBeVisible({ timeout: 30_000 });
    await expect(page.locator(".setup-card")).toHaveCount(0);
    // Widget ausgeblendet: die Karte kommt zurück
    await hideOrgWidget(page);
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

    // «×» per Tastatur mit Rückfrage, danach wieder einblenden (API)
    await card.getByRole("button", { name: so.card.hideCard }).focus();
    await page.keyboard.press("Enter");
    const confirm = page.getByRole("alertdialog");
    await confirm.getByRole("button", { name: so.card.hide }).focus();
    await page.keyboard.press("Enter");
    await expect(card).toHaveCount(0);
    await setCard(page.request, false);
    await resetLayout(page, "admin");
  });
}

for (const width of [1440, 390]) {
  test(`Einrichtung: Filter, nicht nötig, doch erledigen, ausblenden (${width} px)`, async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width, height: width > 640 ? 900 : 844 });
    await page.goto("/");
    const status = await setMode(page.request, "card");
    expect([200, 409]).toContain(status);
    await setCard(page.request, false);

    // Ein Vereinsschritt, der sich als «nicht nötig» markieren lässt und gerade offen ist
    const before = await setupState(page.request);
    const candidate = before.steps.find(
      (step) => step.scope === "tenant" && step.permitted && step.can_mark_not_needed && step.feature_state !== "locked"
        && ["open", "skipped", "not_needed"].includes(step.status),
    );
    test.skip(!candidate, "kein offener Vereinsschritt im E2E-Mandanten");
    await setStep(page.request, candidate!.key, "open");

    const so = await messages(page, "setupOverview");
    const setup = await messages(page, "setup");
    const title = setup.steps[candidate!.key].title as string;

    await page.goto("/tenant-settings/setup");
    if (width <= 640) {
      await expect(page.getByRole("heading", { name: so.page.title })).toBeVisible({ timeout: 30_000 });
    } else {
      await expect(page.getByRole("heading", { level: 1, name: so.page.title })).toBeVisible({ timeout: 30_000 });
    }
    await shoot(page, "uebersicht", width);

    // Filter: ein Tab-Halt, Pfeil rechts wählt «Offen»
    const all = page.getByRole("tab", { name: new RegExp(`^${so.page.filter.all}`) });
    await all.focus();
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("tab", { name: new RegExp(`^${so.page.filter.open}`) })).toHaveAttribute("aria-selected", "true");

    // «Nicht nötig» per Tastatur, Rückfrage per Tastatur bestätigen
    const row = page.locator(`tr[data-step="${candidate!.key}"]`);
    await row.getByRole("button", { name: `${so.page.markNotNeeded}: ${title}` }).focus();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("alertdialog");
    await expect(dialog).toContainText(title);
    await dialog.getByRole("button", { name: so.page.markNotNeeded }).focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText(so.page.markedNotNeeded.replace("{step}", title))).toBeVisible();
    await expect(row).toHaveCount(0); // Filter «Offen»

    // Filter «Nicht nötig» → «Doch erledigen» per Tastatur
    await page.getByRole("tab", { name: new RegExp(`^${so.page.filter.not_needed}`) }).click();
    await row.getByRole("button", { name: `${so.page.reopen}: ${title}` }).focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText(so.page.reopened.replace("{step}", title))).toBeVisible();
    expect((await setupState(page.request)).steps.find((step) => step.key === candidate!.key)?.status).toBe("open");

    // Bereich ausblenden (nur aus dem Kartenmodus sicher) und wieder einblenden
    if (status === 200) {
      await page.getByRole("button", { name: so.page.hideArea }).first().click();
      const confirm = page.getByRole("alertdialog");
      await confirm.getByRole("button", { name: so.page.hideArea }).click();
      await expect(page.getByText(so.page.hiddenNotice)).toBeVisible();
      expect((await setupState(page.request)).mode).toBe("off");
      await page.goto("/");
      await expect(page.getByRole("heading", { name: so.card.titleAdmin })).toHaveCount(0);
      await page.goto("/tenant-settings/setup");
      await page.getByRole("button", { name: so.page.showArea }).click();
      await expect(page.getByText(so.page.areaShown)).toBeVisible();
      expect((await setupState(page.request)).mode).toBe("card");
    }
  });
}

test.describe("Übersicht · Admin", () => {
  test("Schwerpunkt Verwaltung mit Organisation und Umschalter", async ({ page }) => {
    test.setTimeout(120_000);
    await resetLayout(page, "admin");
    await openHome(page, 1440);
    const { d, mobile, w } = await texts(page);
    await expect(page.getByRole("heading", { name: w("org") })).toBeVisible();
    await expect(page.getByRole("heading", { name: w("access") })).toBeVisible();
    // Einrichtungsstand steht im Widget, die Karte (1.11) fällt weg
    await expect(page.locator(".setup-card")).toHaveCount(0);
    const focus = page.getByRole("tablist", { name: d.focusLabel });
    await expect(focus).toBeVisible();
    const admin = focus.getByRole("tab", { name: d.focus.admin });
    await expect(admin).toHaveAttribute("aria-selected", "true");
    await noPermissionKeys(page);
    await shot(page, "admin");

    // Schwerpunkt per Tastatur wechseln (Pfeil rechts) und zurück
    await admin.focus();
    await page.keyboard.press("ArrowRight");
    await expect(focus.getByRole("tab").nth(1)).toHaveAttribute("aria-selected", "true", { timeout: 15_000 });
    await page.waitForLoadState("networkidle");
    await shot(page, "admin-schwerpunkt-2");
    await focus.getByRole("tab", { name: d.focus.admin }).click();
    await expect(focus.getByRole("tab", { name: d.focus.admin })).toHaveAttribute("aria-selected", "true", { timeout: 15_000 });

    await openHome(page, 390);
    await expect(page.getByRole("button", { name: mobile.tabs.quickActions })).toBeVisible();
    await shot(page, "admin");
    await resetLayout(page, "admin");
  });
});
