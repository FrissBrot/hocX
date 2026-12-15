import { expect, test, type APIRequestContext } from "@playwright/test";

import { openProtocol } from "./protocol-page";

// Lesekreise aus Matrizen (1.17, L4): Kreis über die Oberfläche an eine Matrix-Zeile binden, Zelle
// der gebundenen Zeile ändern (Kennzeichen im Editor), Protokoll abschliessen → Person im Kreis.
// Screenshots Light/Dark, 1440/390 unter test-results/matrix-kreise-117/.

const SHOTS = "test-results/matrix-kreise-117";

async function post(request: APIRequestContext, path: string, data: unknown, method: "post" | "patch" = "post") {
  const response = await request[method](path, { data });
  expect(response.ok(), `${method.toUpperCase()} ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

test("Lesekreis aus Matrix: binden, Zeile ändern, abschliessen", async ({ page, request }) => {
  test.setTimeout(180_000);
  const stamp = `${Date.now()}`;
  const circleName = `Leitung L4 ${stamp}`;
  const templateName = `E2E Matrix ${stamp}`;
  const person = await post(request, "/api/participants", { display_name: `Mira Matrix ${stamp}` });
  const template = await post(request, "/api/templates", { name: templateName, protocol_number_pattern: "MX-{n}", title_pattern: "Matrix {dd.mm.yyyy}", auto_create_next_protocol: false });
  const definition = await post(request, "/api/element-definitions", {
    title: "Einteilung",
    blocks: [{
      id: 1, title: "Gruppen", block_title: "Gruppen", element_type_id: 11, render_type_id: 5, sort_index: 10,
      configuration_json: {
        mode: "manual",
        rows: [{ id: "r1", label: "Leitung", row_type: "participants" }, { id: "r2", label: "Notiz", row_type: "text" }],
        columns: [{ id: "c1", title: "Gruppe A" }, { id: "c2", title: "Gruppe B" }],
      },
    }],
  });
  await post(request, `/api/templates/${template.id}/elements`, { element_definition_id: definition.id, sort_index: 10 });
  const protocol = await post(request, "/api/protocols/from-template", { template_id: template.id, protocol_date: new Date().toISOString().slice(0, 10), title: `Matrix ${stamp}` });
  const circle = await post(request, "/api/reading-circles", { name: circleName, description: null, members: [] });

  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/users/reading-circles");
    await page.getByRole("button", { name: circleName, exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Lesekreis bearbeiten" });
    await dialog.getByRole("switch", { name: "Personen aus einer Liste oder Matrix übernehmen" }).focus();
    await page.keyboard.press("Space");
    // Tastatur: Herkunft per Pfeiltaste auf «Matrix»
    await dialog.getByRole("radio", { name: "Liste" }).focus();
    await page.keyboard.press("ArrowRight");
    await expect(dialog.getByRole("radio", { name: "Matrix" })).toBeChecked();
    await dialog.getByRole("button", { name: /^Sitzungsvorlage/ }).click();
    await page.getByRole("option", { name: templateName }).click();
    await dialog.getByRole("button", { name: /^Matrix-Zeile/ }).click();
    await page.getByRole("option", { name: /Gruppen › Leitung/ }).click();
    await expect(dialog.getByText("Noch kein abgeschlossenes Protokoll", { exact: false })).toBeVisible();
    for (const theme of ["light", "dark"]) {
      await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      await page.screenshot({ path: `${SHOTS}/kreis-dialog-${theme}-1440.png`, fullPage: true });
    }
    await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
    await dialog.getByRole("button", { name: "Speichern" }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByText(`aus Matrix «${templateName}» · Leitung`)).toBeVisible();

    // Zelle der gebundenen Zeile setzen (Sitzung mit zweitem Faktor) - wirkt erst beim Abschluss
    const elements = await (await request.get(`/api/protocols/${protocol.id}/elements`)).json();
    const block = elements.flatMap((element: { blocks: { id: string; element_type_code: string }[] }) => element.blocks)
      .find((item: { element_type_code: string }) => item.element_type_code === "matrix");
    await post(request, `/api/protocol-element-blocks/${block.id}/matrix-cells`, {
      cells: [{ row_id: "r1", column_id: "c1", value: { participant_ids: [person.id] } }],
    }, "patch");
    let circles = await (await request.get("/api/reading-circles?include_archived=true")).json();
    expect(circles.find((row: { id: string }) => row.id === circle.id).members).toHaveLength(0);

    // Kennzeichen im Desktop-Editor; mobil (390) gibt es einen eigenen Editor ohne Matrix-Karten
    await page.setViewportSize({ width: 1440, height: 1000 });
    await openProtocol(page, protocol.id);
    const marker = page.getByTestId("matrix-circle-row").first();
    await expect(marker).toContainText(`steuert Lesekreis ${circleName}`);
    await marker.scrollIntoViewIfNeeded();
    for (const theme of ["light", "dark"]) {
      await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      await page.screenshot({ path: `${SHOTS}/editor-kennzeichen-${theme}-1440.png` });
    }
    await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`/protocols/${protocol.id}`);
    await expect(page.locator(".mobile-editor-section").first()).toBeVisible({ timeout: 30_000 });
    await page.screenshot({ path: `${SHOTS}/editor-mobil-light-390.png` });

    await post(request, `/api/protocols/${protocol.id}`, { status: "abgeschlossen" }, "patch");
    circles = await (await request.get("/api/reading-circles?include_archived=true")).json();
    const members = circles.find((row: { id: string }) => row.id === circle.id).members as { id: string; from_source: boolean }[];
    expect(members.map((member) => member.id)).toContain(person.id);
    expect(members.every((member) => member.from_source)).toBeTruthy();

    await page.setViewportSize({ width: 390, height: 900 });
    await page.goto("/users/reading-circles");
    await page.getByRole("button", { name: circleName, exact: true }).click();
    await expect(page.getByRole("list", { name: "Mitglieder mit Herkunft" })).toContainText(person.display_name);
    await expect(page.getByText(/Stand aus Protokoll/)).toBeVisible();
    for (const theme of ["light", "dark"]) {
      await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      await page.screenshot({ path: `${SHOTS}/kreis-gebunden-${theme}-390.png`, fullPage: true });
    }
  } finally {
    await request.delete(`/api/reading-circles/${circle.id}/source?keep_members=false`);
    await request.patch(`/api/reading-circles/${circle.id}`, { data: { archived: true } });
  }
});
