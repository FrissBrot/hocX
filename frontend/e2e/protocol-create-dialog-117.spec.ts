import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

// Dialog «Neues Protokoll» (1.17, Design «Protokoll erstellen»): Vorlage wählen (Liste mit Suche),
// Datum aus der «nächsten Sitzung» der Vorlage, Vorschau, Doppel-Hinweis am selben Datum, alles per
// Tastatur. Screenshots unter test-results/protokoll-neu-117/ (Light/Dark, 1440 und 390).

const SHOTS = "test-results/protokoll-neu-117";

async function post(request: APIRequestContext, path: string, data: unknown) {
  const response = await request.post(path, { data });
  expect(response.ok(), `POST ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

function isoInDays(days: number): string {
  return new Date(Date.now() + days * 86_400_000).toISOString().slice(0, 10);
}

function swiss(iso: string): string {
  const [year, month, day] = iso.split("-");
  return `${day}.${month}.${year}`;
}

async function setup(request: APIRequestContext) {
  const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
  const name = `E2E Neu ${suffix}`;
  // Eigenes Nummern-Präfix je Lauf: Protokollnummern sind je Mandant eindeutig, «N-{n}» wäre durch
  // andere E2E-Vorlagen schon belegt und die Vorschau zeigte N-2, N-3 …
  const prefix = `E${Math.round(Math.random() * 1e9).toString(36)}`;
  const template = await post(request, "/api/templates", { name, protocol_number_pattern: `${prefix}-{n}`, title_pattern: "{n}. Sitzung vom {dd.mm.yyyy}", auto_create_next_protocol: false });
  const nextDate = isoInDays(21);
  const event = await post(request, "/api/events", { event_date: nextDate, title: `E2E Nächste ${suffix}`, tag: `e2e-neu-${suffix}` });
  const patched = await request.patch(`/api/templates/${template.id}`, { data: { next_event_id: event.id } });
  expect(patched.ok(), await patched.text()).toBeTruthy();
  return { template: template as { id: string }, name, nextDate, prefix };
}

async function shoot(page: Page, name: string) {
  await page.screenshot({ path: `${SHOTS}/${name}-light-${page.viewportSize()?.width}.png` });
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "dark"));
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${SHOTS}/${name}-dark-${page.viewportSize()?.width}.png` });
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
  await page.waitForTimeout(150);
}

async function chooseTemplate(page: Page, dialog: ReturnType<Page["getByRole"]>, name: string) {
  const search = dialog.getByPlaceholder("Vorlage suchen");
  if (await search.count()) await search.fill(name);
  await dialog.getByRole("radio", { name: new RegExp(name) }).click();
}

test.describe("Dialog «Neues Protokoll» (1.17)", () => {
  test("Vorschlag nächste Sitzung, Vorschau, Erstellen und Doppel-Hinweis (1440)", async ({ request, page }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width: 1440, height: 900 });
    const { name, nextDate, prefix } = await setup(request);
    await page.goto("/protocols");
    await page.getByRole("button", { name: /Neues Protokoll/ }).first().click();
    const dialog = page.getByRole("dialog", { name: "Neues Protokoll" });
    await expect(dialog).toBeVisible();
    await chooseTemplate(page, dialog, name);

    // Datum aus der «nächsten Sitzung» der Vorlage, mit Herkunft und Vorschau
    await expect(dialog.getByRole("textbox", { name: "Datum der Sitzung" })).toHaveValue(swiss(nextDate));
    await expect(dialog.getByRole("button", { name: /Nächste Sitzung/ })).toHaveAttribute("aria-pressed", "true");
    await expect(dialog.getByText(`Nr. ${prefix}-1`)).toBeVisible();
    await expect(dialog.getByText(`1. Sitzung vom ${swiss(nextDate)}`)).toBeVisible();
    await page.mouse.move(10, 10);
    await shoot(page, "vorschlag");

    // «Heute» per Tastatur, dann zurück zur nächsten Sitzung
    await dialog.getByRole("button", { name: "Heute" }).focus();
    await page.keyboard.press("Enter");
    await expect(dialog.getByRole("button", { name: "Heute" })).toHaveAttribute("aria-pressed", "true");
    await dialog.getByRole("button", { name: /Nächste Sitzung/ }).focus();
    await page.keyboard.press("Enter");

    await dialog.getByRole("button", { name: "Protokoll erstellen" }).focus();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/protocols\/[0-9a-f-]{36}$/, { timeout: 30_000 });

    // Zweites Protokoll am selben Datum: Hinweis mit Link, Erstellen gesperrt
    await page.goto("/protocols");
    await page.getByRole("button", { name: /Neues Protokoll/ }).first().click();
    const again = page.getByRole("dialog", { name: "Neues Protokoll" });
    await chooseTemplate(page, again, name);
    await again.getByRole("textbox", { name: "Datum der Sitzung" }).fill(swiss(nextDate));
    await page.keyboard.press("Tab");
    await expect(again.getByText(/gibt es schon ein Protokoll dieser Vorlage/)).toBeVisible();
    await expect(again.getByRole("link", { name: "Öffnen" })).toBeVisible();
    await expect(again.getByRole("button", { name: "Protokoll erstellen" })).toBeDisabled();
    await page.mouse.move(10, 10);
    await shoot(page, "doppel");
    await page.keyboard.press("Escape");
    await expect(again).toHaveCount(0);
  });

  test("Bottom-Sheet auf dem Smartphone (390)", async ({ request, page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width: 390, height: 844 });
    const { name, nextDate, prefix } = await setup(request);
    await page.goto("/protocols");
    await page.locator(".mobile-fab").click();
    const sheet = page.getByRole("dialog", { name: "Neues Protokoll" });
    await expect(sheet).toBeVisible();
    await chooseTemplate(page, sheet, name);
    await expect(sheet.getByRole("textbox", { name: "Datum der Sitzung" })).toHaveValue(swiss(nextDate));
    await expect(sheet.getByText(`Nr. ${prefix}-1`)).toBeVisible();
    await shoot(page, "sheet");
  });
});
