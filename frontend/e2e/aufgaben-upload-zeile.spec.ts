import { test, expect, type APIRequestContext, type Page } from "@playwright/test";

// «Meine Aufgaben» mit Upload in der Zeile (Design «hocX Meine Aufgaben Upload», 1.17): runder
// Knopf in der ersten Spalte statt Abhak-Feld, Link «Datei hochladen» in der Quellzeile, keine
// Spalte «Aktion», Datei auf die Zeile ziehen («Loslassen zum Hochladen» → «… hochgeladen»).
// Tastatur: der Knopf öffnet den Dialog. Dazu die Abgaben-Karten (Design «Abgaben Karten»).
// Screenshots Light/Dark, 1440 und 390 px nach test-results/aufgaben-upload/.

const SHOTS = "test-results/aufgaben-upload";

async function ok(request: APIRequestContext, method: "post" | "patch", url: string, data?: unknown) {
  const response = await request[method](url, data === undefined ? {} : { data });
  expect(response.ok(), `${method.toUpperCase()} ${url}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

async function setTheme(page: Page, theme: string) {
  await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
  await page.reload();
}

/** Datei per echtem DragEvent (dataTransfer mit «Files») auf die Zeile ziehen. */
async function dragFile(page: Page, row: ReturnType<Page["locator"]>, type: "dragenter" | "dragover" | "dragleave" | "drop", name: string) {
  const transfer = await page.evaluateHandle((fileName) => {
    const data = new DataTransfer();
    data.items.add(new File([`%PDF-1.7\n%${fileName}\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n`], fileName, { type: "application/pdf" }));
    return data;
  }, name);
  await row.dispatchEvent(type, { dataTransfer: transfer });
}

test("Meine Aufgaben: Datei hochladen in der Zeile, Abgaben-Karten", async ({ request, page }) => {
  test.setTimeout(300_000);
  const suffix = Date.now();
  const session = await (await request.get("/api/auth/session")).json();
  const me = session.user.id as string;
  const makeTodo = async (label: string) => {
    const todo = await ok(request, "post", "/api/todos", { task: `${label} ${suffix}`, tags: ["E2E"] });
    await ok(request, "patch", `/api/protocol-todos/${todo.id}`, { assigned_participant_ids: [me] });
    await ok(request, "post", `/api/protocol-todos/${todo.id}/create-submission`);
    return todo as { id: string; task: string };
  };
  const shot = await makeTodo("Inserat Sponsoring");
  const dropped = await makeTodo("Kursbestätigung");
  const plain = await ok(request, "post", "/api/todos", { task: `Hallenbelegung ${suffix}`, tags: ["E2E"] }) as { id: string; task: string };
  await ok(request, "patch", `/api/protocol-todos/${plain.id}`, { assigned_participant_ids: [me] });

  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/my-tasks");
  const search = page.getByPlaceholder("Pendenzen durchsuchen").first();
  await expect(search).toBeVisible({ timeout: 60_000 });
  await search.fill(String(suffix));
  await expect(page.getByRole("columnheader", { name: "Aktion" })).toHaveCount(0);

  const row = page.locator("tr.todo-v2-row", { hasText: shot.task });
  const button = row.locator("td.todo-v2-check-cell").getByRole("button", { name: `Datei hochladen: ${shot.task}` });
  await expect(button).toBeVisible();
  await expect(row.locator(".todo-v2-source")).toContainText("oder hierher ziehen");
  // Abhak-Feld der normalen Pendenz bleibt, vertikal mittig in der Zeile
  const plainRow = page.locator("tr.todo-v2-row", { hasText: plain.task });
  const box = (await plainRow.locator(".todo-v2-check").boundingBox())!;
  const cell = (await plainRow.locator("td.todo-v2-check-cell").boundingBox())!;
  expect(Math.abs(box.y + box.height / 2 - (cell.y + cell.height / 2))).toBeLessThan(3);

  for (const theme of ["light", "dark"] as const) {
    await setTheme(page, theme);
    await page.getByPlaceholder("Pendenzen durchsuchen").first().fill(String(suffix));
    await expect(row).toBeVisible({ timeout: 30_000 });
    await page.screenshot({ path: `${SHOTS}/liste-1440-${theme}.png`, fullPage: true });
    await dragFile(page, row, "dragenter", "Inserat-Sponsoring.pdf");
    await dragFile(page, row, "dragover", "Inserat-Sponsoring.pdf");
    await expect(row).toContainText("Loslassen zum Hochladen");
    await page.screenshot({ path: `${SHOTS}/ziehen-1440-${theme}.png`, fullPage: true });
    await dragFile(page, row, "dragleave", "Inserat-Sponsoring.pdf");
  }
  await setTheme(page, "light");
  await page.getByPlaceholder("Pendenzen durchsuchen").first().fill(String(suffix));

  // Tastatur: Knopf fokussieren, Enter öffnet den Dialog mit der Ablage
  await page.locator("tr.todo-v2-row", { hasText: shot.task }).getByRole("button", { name: `Datei hochladen: ${shot.task}` }).first().focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".todo-edit-modal")).toBeVisible({ timeout: 30_000 });
  await page.keyboard.press("Escape");

  // Ziehen lädt über den Abgabe-Weg hoch
  const dropRow = page.locator("tr.todo-v2-row", { hasText: dropped.task });
  const uploadResponse = page.waitForResponse((response) => response.url().includes(`/api/protocol-todos/${dropped.id}/submission-upload`));
  await dragFile(page, dropRow, "dragenter", "Kurs.pdf");
  await dragFile(page, dropRow, "drop", "Kurs.pdf");
  expect((await uploadResponse).ok()).toBeTruthy();
  await expect(page.getByText("Kurs.pdf hochgeladen").first()).toBeVisible({ timeout: 30_000 });
  for (const theme of ["light", "dark"] as const) {
    await page.evaluate((value) => { document.documentElement.dataset.theme = value; }, theme);
    await page.screenshot({ path: `${SHOTS}/hochgeladen-1440-${theme}.png`, fullPage: true });
  }

  // Smartphone: eigene Mobilansicht (kein Ziehen)
  await page.setViewportSize({ width: 390, height: 844 });
  for (const theme of ["light", "dark"] as const) {
    await setTheme(page, theme);
    await page.screenshot({ path: `${SHOTS}/liste-390-${theme}.png`, fullPage: true });
  }

  // Abgaben-Karten: gleiche Höhe, Fuss unten, Zugang im Fuss
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/submission-assignments", { timeout: 30_000 });
  const card = page.locator("article.subm-card").first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  const cards = page.locator("article.subm-card");
  if ((await cards.count()) > 1) {
    const [a, b] = [(await cards.nth(0).boundingBox())!, (await cards.nth(1).boundingBox())!];
    if (Math.abs(a.y - b.y) < 2) expect(Math.abs(a.height - b.height)).toBeLessThan(2);
  }
  for (const theme of ["light", "dark"] as const) {
    await setTheme(page, theme);
    await expect(card).toBeVisible({ timeout: 30_000 });
    await page.screenshot({ path: `${SHOTS}/abgaben-1440-${theme}.png`, fullPage: true });
  }
  await page.setViewportSize({ width: 390, height: 844 });
  for (const theme of ["light", "dark"] as const) {
    await setTheme(page, theme);
    await page.screenshot({ path: `${SHOTS}/abgaben-390-${theme}.png`, fullPage: true });
  }
  await setTheme(page, "light");
});
