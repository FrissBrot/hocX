import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { loadNamespace } from "../i18n/load-messages";
import { authFiles } from "./auth";

// Kontaktdaten (1.17, P2): Personenseite mit Recht und MFA-Sitzung (Admin mit TOTP) – bearbeiten,
// Verlauf, «Wert samt Verlauf entfernen»; ohne «Kontaktdaten ansehen» (Writer) fehlt die Karte ganz,
// der Übername steht trotzdem beim Namen; Selbstbearbeitung unter «Mein Profil» (Writer) mit eigenem
// Verlauf; Aufbewahrung «Verlauf alter Kontaktwerte»; Rechte-Oberfläche mit dem neuen Recht.
// Der Hinweis ohne MFA-Sitzung ist im Komponententest abgedeckt (person-contact-section.test.tsx):
// ein Konto mit dem Recht, aber ohne Faktor, liesse sich im geteilten Demo-Mandanten nur über eine
// MFA-pflichtige Rolle für ein geteiltes Konto herstellen. Screenshots hell/dunkel, 1440 und 390 px.

/* eslint-disable @typescript-eslint/no-explicit-any */
const c = loadNamespace("messages/de", "contactDetails") as any;
// writer@hocx.local hat im Demo-Seed preferred_language "en": seine Seiten erscheinen englisch.
const cw = loadNamespace("messages/en", "contactDetails") as any;
const ts = loadNamespace("messages/de", "tenantSettings") as any;
const roles = loadNamespace("messages/de", "roles") as any;
/* eslint-enable @typescript-eslint/no-explicit-any */
const DIR = "test-results/kontaktdaten";

async function shoot(page: Page, name: string, width: number) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `${DIR}/${name}-${theme}-${width}.png`, fullPage: true });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
  expect.soft(await page.evaluate(() => document.documentElement.scrollWidth), `${name}: Seitenbreite bei ${width} px`).toBeLessThanOrEqual(width);
}

async function createPerson(api: APIRequestContext, suffix: string) {
  const response = await api.post("/api/participants", { data: { display_name: `E2E Kontakt ${suffix}`, first_name: "E2E", last_name: `Kontakt ${suffix}` } });
  expect(response.ok(), await response.text()).toBeTruthy();
  return (await response.json()) as { id: string; display_name: string };
}

for (const width of [1440, 390]) {
  test(`Personenseite: Kontaktdaten bearbeiten, Verlauf, Wert samt Verlauf entfernen (${width} px)`, async ({ browser }) => {
    test.setTimeout(180_000);
    const admin = await browser.newContext({ storageState: authFiles.admin, viewport: { width, height: width > 640 ? 900 : 844 } });
    const page = await admin.newPage();
    const person = await createPerson(admin.request, `${width}-${Date.now()}`);
    try {
      await page.goto(`/participants/${person.id}`);
      const card = page.getByTestId("person-contact-section");
      await expect(card.getByText(c.person.empty)).toBeVisible({ timeout: 30_000 });
      await page.waitForLoadState("networkidle").catch(() => undefined);

      // Bearbeiten per Tastatur: Felder ausfüllen, Enter speichert (Formular-Submit)
      await card.getByRole("button", { name: c.actions.edit }).click();
      const dialog = page.getByRole("dialog", { name: c.edit.titleFor.replace("{name}", person.display_name) });
      await expect(dialog).toBeVisible();
      await dialog.getByRole("textbox", { name: c.fields.nickname }).fill("Flamme");
      await dialog.getByRole("textbox", { name: c.fields.street }).fill("Bahnhofstrasse 1");
      await dialog.getByRole("textbox", { name: c.fields.zip }).fill("8001");
      await dialog.getByRole("textbox", { name: c.fields.town }).fill("Zürich");
      await dialog.getByRole("textbox", { name: c.fields.phone_mobile }).fill("079 123 45 67");
      await dialog.getByLabel(c.fields.birthdate).fill("05.04.1990");
      await shoot(page, `01-bearbeiten`, width);
      await dialog.getByRole("textbox", { name: c.fields.town }).press("Enter");
      await expect(dialog).toHaveCount(0);
      await expect(card.getByTestId("contact-fact-phone_mobile")).toHaveText(/\+41 79 123 45 67/);
      await expect(card.getByText("8001 Zürich")).toBeVisible();
      await expect(page.getByTestId("person-nickname")).toHaveText(c.nicknameQuoted.replace("{nickname}", "Flamme"));

      // Zweite Änderung, damit der Verlauf einen alten Wert zeigt
      await card.getByRole("button", { name: c.actions.edit }).click();
      await dialog.getByRole("textbox", { name: c.fields.phone_mobile }).fill("+41 79 765 43 21");
      await dialog.getByRole("button", { name: c.edit.save }).click();
      await expect(dialog).toHaveCount(0);
      await card.scrollIntoViewIfNeeded();
      await shoot(page, `02-karte`, width);

      await card.getByRole("button", { name: c.actions.history }).click();
      const history = page.getByRole("dialog", { name: c.history.titleFor.replace("{name}", person.display_name) });
      await expect(history.locator(".contact-history-old", { hasText: "+41 79 123 45 67" })).toBeVisible();
      await shoot(page, `03-verlauf`, width);

      // «Wert samt Verlauf entfernen»: Feld wählen, Rückfrage bestätigen
      await history.getByRole("button", { name: c.erase.choose }).click();
      await page.getByRole("option", { name: /^Mobile/ }).click();
      await history.getByRole("button", { name: c.erase.action }).click();
      const confirm = page.getByRole("alertdialog").or(page.getByRole("dialog", { name: /samt Verlauf entfernen\?/ }));
      await expect(confirm).toBeVisible();
      await shoot(page, `04-entfernen-rueckfrage`, width);
      await confirm.getByRole("button", { name: c.erase.confirmLabel }).click();
      await expect(page.getByText("«Mobile» und 2 Verlaufseinträge entfernt.").first()).toBeVisible();
      await expect(history.locator(".contact-history-old", { hasText: "+41 79 123 45 67" })).toHaveCount(0);
      await page.keyboard.press("Escape");
      await expect(card.getByTestId("contact-fact-phone_mobile")).toHaveText(new RegExp(c.emptyValue));

      // Ohne «Kontaktdaten ansehen» (Writer: Teilnehmende verwalten): keine Karte, kein Aufruf, Übername beim Namen
      const writer = await browser.newContext({ storageState: authFiles.writer, viewport: { width, height: 900 } });
      const writerPage = await writer.newPage();
      const calls: string[] = [];
      writerPage.on("request", (request) => { if (request.url().includes("/contact")) calls.push(request.url()); });
      await writerPage.goto(`/participants/${person.id}`);
      await expect(writerPage.getByTestId("person-nickname")).toHaveText(cw.nicknameQuoted.replace("{nickname}", "Flamme"), { timeout: 30_000 });
      await expect(writerPage.getByTestId("person-contact-section")).toHaveCount(0);
      expect(calls).toEqual([]);
      expect((await writer.request.get(`/api/participants/${person.id}/contact`)).status()).toBe(403);
      await writer.close();
    } finally {
      await admin.request.delete(`/api/participants/${person.id}`);
      await admin.close();
    }
  });

  test(`Mein Profil: eigene Kontaktdaten und eigener Verlauf (${width} px)`, async ({ browser }) => {
    test.setTimeout(120_000);
    const writer = await browser.newContext({ storageState: authFiles.writer, viewport: { width, height: width > 640 ? 900 : 844 } });
    const page = await writer.newPage();
    const town = `Bern ${width}-${Date.now() % 100000}`;
    await page.goto(width > 640 ? "/profile" : "/profile/account");
    const section = page.getByTestId("profile-contact-section");
    await expect(section).toBeVisible({ timeout: 30_000 });
    await page.waitForLoadState("networkidle").catch(() => undefined);
    await section.getByRole("button", { name: cw.actions.edit }).click();
    const dialog = page.getByRole("dialog", { name: cw.edit.titleOwn });
    await dialog.getByRole("textbox", { name: cw.fields.town }).fill(town);
    await dialog.getByRole("textbox", { name: cw.fields.zip }).fill("3000");
    await dialog.getByRole("button", { name: cw.edit.save }).click();
    await expect(dialog).toHaveCount(0);
    await expect(section.getByText(`3000 ${town}`)).toBeVisible();
    await shoot(page, `05-profil`, width);

    await section.getByRole("button", { name: cw.actions.historyOwn }).click();
    const history = page.getByRole("dialog", { name: cw.history.titleOwn });
    await expect(history.getByRole("cell", { name: town }).first()).toBeVisible();
    await expect(history.getByText(new RegExp(`\\(${cw.history.source.self}\\)`)).first()).toBeVisible();
    await shoot(page, `06-profil-verlauf`, width);
    await writer.close();
  });
}

test("Aufbewahrung: Verlauf alter Kontaktwerte, Rechte-Oberfläche mit neuem Recht", async ({ browser }) => {
  test.setTimeout(120_000);
  const admin = await browser.newContext({ storageState: authFiles.admin, viewport: { width: 1440, height: 900 } });
  const page = await admin.newPage();
  const before = await (await admin.request.get("/api/retention/policy")).json();
  try {
    await page.goto("/tenant-settings/privacy?tab=retention");
    const rule = page.getByRole("switch", { name: ts.retention.rules.contact_history_months.label });
    await expect(rule).toBeVisible({ timeout: 30_000 });
    await page.waitForLoadState("networkidle").catch(() => undefined);
    if (!(await rule.isChecked())) await rule.press("Space");
    await expect(rule).toBeChecked();
    await page.getByRole("button", { name: ts.retention.save, exact: true }).click();
    await expect(page.getByText(ts.retention.saved).first()).toBeVisible();
    expect((await (await admin.request.get("/api/retention/policy")).json()).contact_history_months).toBe(24);
    await shoot(page, "07-aufbewahrung", 1440);

    const list = await (await admin.request.get("/api/roles")).json();
    const writerRole = list.find((role: { system_key: string | null }) => role.system_key === "writer"); // rbac-ok: Testdaten auswählen
    await page.goto(`/users/roles?role=${writerRole.id}`);
    const editor = page.getByRole("dialog");
    const details = roles.permissions.participants.contact_details;
    // Das MFA-Badge steht im selben Span wie das Label → Textanfang statt exakter Text
    const detailsLabel = editor.getByText(new RegExp(`^${details.label}`)).first();
    await expect(detailsLabel).toBeVisible({ timeout: 30_000 });
    await expect(editor.getByText(details.description)).toBeVisible();
    await expect(editor.getByText(roles.permissions.participants.contacts.label, { exact: true })).toBeVisible();
    await detailsLabel.scrollIntoViewIfNeeded();
    await shoot(page, "08-rechte", 1440);
  } finally {
    await admin.request.put("/api/retention/policy", { data: before });
    await admin.close();
  }
});
