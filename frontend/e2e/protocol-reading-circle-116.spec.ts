import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { openProtocol } from "./protocol-page";

// Lesekreis im Protokoll-Kopf (1.16): Chip statt grossem Knopf in der Gruppe «Zugriff», Popover mit
// allen Kreisen (Zusammenfassung, archivierte sichtbar und nicht wählbar), Mitglieder des gewählten
// Kreises und Link zur Verwaltung; Wahl speichert sofort. Screenshots Light/Dark unter
// test-results/lesekreis-protokoll/ (der Protokoll-Editor ist erst ab 901 px der Desktop-Editor).

const SHOTS = "test-results/lesekreis-protokoll";

async function post(request: APIRequestContext, path: string, data: unknown) {
  const response = await request.post(path, { data });
  expect(response.ok(), `POST ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

async function setTheme(page: Page, theme: "light" | "dark") {
  await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
  await page.waitForTimeout(400);
}

test("Lesekreis im Protokoll-Kopf: Chip, Popover, archiviert nicht wählbar, sofort gespeichert", async ({ request, page }) => {
  test.setTimeout(120_000);
  const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;
  const options = (await (await request.get("/api/reading-circles/member-options")).json()) as { roles: { id: string }[]; people: { id: string }[] };
  const members = [
    ...options.roles.slice(0, 1).map((role) => ({ kind: "role", id: role.id })),
    ...options.people.slice(0, 2).map((person) => ({ kind: "user", id: person.id })),
  ];
  const board = await post(request, "/api/reading-circles", { name: `Vorstand LK ${suffix}`, description: "Vorstand und Revision", members });
  const team = await post(request, "/api/reading-circles", { name: `Leitung LK ${suffix}`, description: null, members: members.slice(0, 1) });
  const old = await post(request, "/api/reading-circles", { name: `Jubiläum LK ${suffix}`, description: null, members: [] });
  const archived = await request.patch(`/api/reading-circles/${old.id}`, { data: { archived: true } });
  expect(archived.ok(), await archived.text()).toBeTruthy();

  const template = await post(request, "/api/templates", { name: `E2E LK ${suffix}`, protocol_number_pattern: "LK-{n}", title_pattern: "LK {dd.mm.yyyy}", auto_create_next_protocol: false });
  const definition = await post(request, "/api/element-definitions", {
    title: "Begrüssung",
    blocks: [{ id: 1, title: "Text", block_title: "Text", element_type_id: 1, render_type_id: 2, sort_index: 10, configuration_json: {} }],
  });
  await post(request, `/api/templates/${template.id}/elements`, { element_definition_id: definition.id, sort_index: 10 });
  const protocol = await post(request, "/api/protocols/from-template", { template_id: template.id, protocol_date: new Date().toISOString().slice(0, 10), title: `E2E LK ${suffix}` });
  const assigned = await request.put(`/api/protocols/${protocol.id}/reading-circle`, { data: { circle_id: board.id } });
  expect(assigned.ok(), await assigned.text()).toBeTruthy();

  await page.setViewportSize({ width: 1440, height: 900 });
  await openProtocol(page, protocol.id);
  const access = page.getByRole("group", { name: "Zugriff" });
  const chip = access.getByRole("button", { name: `Lesekreis: ${board.name}` });
  await expect(chip).toBeVisible();
  // Chip so hoch wie die übrigen Kopf-Chips: die Meta-Zeile bricht nicht um
  const chipBox = await chip.boundingBox();
  expect(chipBox?.height ?? 0).toBeLessThan(34);
  for (const theme of ["light", "dark"] as const) {
    await setTheme(page, theme);
    await page.screenshot({ path: `${SHOTS}/kopf-${theme}-1440.png`, clip: { x: 0, y: 0, width: 1440, height: 220 } });
  }
  await setTheme(page, "light");

  // Tastatur: Enter öffnet, Fokus im Popover
  await chip.focus();
  await page.keyboard.press("Enter");
  const popover = page.getByRole("dialog", { name: "Lesekreis wählen" });
  await expect(popover).toBeVisible();
  await expect(popover.getByRole("menuitemradio", { name: /Kein Lesekreis/ })).toContainText("Bisherige Regel");
  await expect(popover.getByRole("menuitemradio", { name: new RegExp(board.name) })).toHaveAttribute("aria-checked", "true");
  await expect(popover.getByRole("menuitemradio", { name: new RegExp(board.name) })).toContainText("Vorstand und Revision");
  const oldOption = popover.getByRole("menuitemradio", { name: new RegExp(old.name) });
  await expect(oldOption).toHaveAttribute("aria-disabled", "true");
  await expect(oldOption).toContainText("archiviert – nicht neu wählbar");
  await expect(popover.getByText("Lesen dieses Protokoll, sobald es abgeschlossen ist")).toBeVisible();
  await expect(popover.getByRole("link", { name: "Lesekreise verwalten" })).toBeVisible();
  for (const theme of ["light", "dark"] as const) {
    await setTheme(page, theme);
    await page.screenshot({ path: `${SHOTS}/popover-${theme}-1440.png` });
  }
  await setTheme(page, "light");

  // Archiviert: Klick ändert nichts; anderer Kreis speichert sofort
  await oldOption.click();
  await expect(chip).toBeVisible();
  await popover.getByRole("menuitemradio", { name: new RegExp(team.name) }).click();
  await expect(page.getByText("Lesekreis gespeichert")).toBeVisible();
  await expect(access.getByRole("button", { name: `Lesekreis: ${team.name}` })).toBeVisible();
  await expect.poll(async () => (await (await request.get(`/api/protocols/${protocol.id}`)).json()).reading_circle_id).toBe(team.id);

  // Escape schliesst, Fokus zurück auf den Chip
  await page.keyboard.press("Escape");
  await expect(popover).toBeHidden();

  // Kein Lesekreis: Hinweis auf die bisherige Regel
  await access.getByRole("button", { name: `Lesekreis: ${team.name}` }).click();
  await popover.getByRole("menuitemradio", { name: /Kein Lesekreis/ }).click();
  await expect(access.getByRole("button", { name: "Kein Lesekreis" })).toBeVisible();
  await expect(popover.getByText("Ohne Lesekreis lesen alle mit «Sitzungen ansehen» das abgeschlossene Protokoll.")).toBeVisible();
  for (const theme of ["light", "dark"] as const) {
    await setTheme(page, theme);
    await page.screenshot({ path: `${SHOTS}/kein-lesekreis-${theme}-1440.png` });
  }
});
