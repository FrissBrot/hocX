import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { loadNamespace } from "../i18n/load-messages";
import { authFiles } from "./auth";

// Profil aus Listen (1.17, P3): Liste mit «Im Profil zeigen» und Spalte «Gültig seit» → Personenseite
// zeigt «Funktionen und Zuweisungen» mit Bezeichnung und Datum (nur die Bezeichnung, keine anderen
// Spalten); Listenformular zeigt den Schalter; Einstellungen › Personen bietet die Liste als
// Funktions-Liste an (ohne Übernahme: der geteilte Demo-Mandant bleibt unverändert). Screenshots
// hell/dunkel, 1440 und 390 px; Verlauf per Tastatur (details/summary).

/* eslint-disable @typescript-eslint/no-explicit-any */
const p = loadNamespace("messages/de", "contactDetails") as any;
const lists = loadNamespace("messages/de", "lists") as any;
const ts = loadNamespace("messages/de", "tenantSettings") as any;
const nav = loadNamespace("messages/de", "nav") as any;
/* eslint-enable @typescript-eslint/no-explicit-any */
const a = p.assignments;
const DIR = "test-results/profil-listen";

async function shoot(page: Page, name: string, width: number) {
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `${DIR}/${name}-${theme}-${width}.png`, fullPage: true });
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
  expect.soft(await page.evaluate(() => document.documentElement.scrollWidth), `${name}: Seitenbreite bei ${width} px`).toBeLessThanOrEqual(width);
}

async function ok<T>(response: Awaited<ReturnType<APIRequestContext["post"]>>): Promise<T> {
  expect(response.ok(), await response.text()).toBeTruthy();
  return (await response.json()) as T;
}

type Definition = { id: string; columns: { id: string; title: string }[] };

for (const width of [1440, 390]) {
  test(`Funktionen und Zuweisungen aus einer Profil-Liste (${width} px)`, async ({ browser }) => {
    test.setTimeout(180_000);
    const admin = await browser.newContext({ storageState: authFiles.admin, viewport: { width, height: width > 640 ? 900 : 844 } });
    const api = admin.request;
    const page = await admin.newPage();
    const suffix = `${width}-${Date.now()}`;
    const person = await ok<{ id: string }>(await api.post("/api/participants", { data: { display_name: `E2E Profil ${suffix}`, first_name: "E2E", last_name: `Profil ${suffix}` } }));
    let listId: string | null = null;
    try {
      const created = await ok<Definition>(await api.post("/api/lists", { data: {
        name: `E2E Kommissionen ${suffix}`,
        columns: [{ title: "Name", value_type: "text" }, { title: "Leitung", value_type: "participants" }, { title: "Notiz", value_type: "text" }, { title: "Ab", value_type: "date" }],
      } }));
      listId = created.id;
      const [name, lead, note, since] = created.columns.map((column) => column.id);
      await ok(await api.patch(`/api/lists/${listId}`, { data: {
        label_column_id: name, responsible_column_id: lead, show_in_profile: true, profile_label: "Kommission", since_column_id: since,
      } }));
      await ok(await api.post(`/api/lists/${listId}/entries`, { data: { values: {
        [name]: { text_value: "Finanzen" }, [lead]: { participant_ids: [person.id] }, [note]: { text_value: "nur intern" }, [since]: { date_value: "2025-01-01" },
      } } }));

      await page.goto(`/participants/${person.id}`);
      const section = page.getByTestId("person-assignments");
      await expect(section.getByRole("heading", { name: a.title })).toBeVisible({ timeout: 30_000 });
      await expect(section.getByText("Kommission", { exact: true })).toBeVisible();
      await expect(section.getByText("Finanzen", { exact: true })).toBeVisible();
      await expect(section.getByText(a.since.replace("{date}", "01.01.2025"))).toBeVisible();
      await expect(section.getByText("nur intern")).toHaveCount(0);
      await expect(section.getByRole("link", { name: a.openList.replace("{list}", `E2E Kommissionen ${suffix}`) })).toBeVisible();
      await section.scrollIntoViewIfNeeded();
      await shoot(page, "01-personenseite", width);

      // Eintrag umbenennen: die Bezeichnung folgt sofort (Abgleich beim Speichern)
      const entries = await ok<{ id: string }[]>(await api.get(`/api/lists/${listId}/entries`));
      await ok(await api.patch(`/api/list-entries/${entries[0].id}`, { data: { values: { [name]: { text_value: "Finanzen & Controlling" } } } }));
      await page.reload();
      await expect(page.getByTestId("person-assignments").getByText("Finanzen & Controlling")).toBeVisible({ timeout: 30_000 });

      if (width > 640) {
        // Listenformular: Schalter «Im Profil zeigen» ist an, «Gültig seit» gewählt
        await page.goto(`/lists?open=${listId}`);
        await page.getByRole("button", { name: lists.actions ?? "Aktionen" }).first().click();
        await page.getByRole("menuitem", { name: lists.edit }).click();
        const dialog = page.getByRole("dialog", { name: lists.formModal.editTitle });
        await expect(dialog.getByRole("switch", { name: lists.profile.show })).toBeChecked({ timeout: 30_000 });
        await expect(dialog.getByRole("textbox", { name: new RegExp(lists.profile.label) })).toHaveValue("Kommission");
        await dialog.getByTestId("list-profile-settings").scrollIntoViewIfNeeded();
        await shoot(page, "02-listenformular", width);
        await page.keyboard.press("Escape");
      }

      // Einstellungen › Personen: Liste ist als Funktions-Liste wählbar (keine Übernahme im Demo-Mandanten)
      await page.goto("/tenant-settings/people");
      await expect(page.getByRole("heading", { name: ts.functionList.title })).toBeVisible({ timeout: 30_000 });
      if (width > 640) await expect(page.getByRole("heading", { name: nav.peopleSettings, level: 1 })).toBeVisible();
      const select = page.getByRole("combobox", { name: ts.functionList.label });
      await expect(select.locator("option", { hasText: `E2E Kommissionen ${suffix}` })).toHaveCount(1);
      await shoot(page, "03-einstellungen-personen", width);
    } finally {
      if (listId) await api.delete(`/api/lists/${listId}`).catch(() => undefined);
      await api.delete(`/api/participants/${person.id}`).catch(() => undefined);
      await admin.close();
    }
  });
}
