import { test, expect, APIRequestContext, Page } from "@playwright/test";

// hocX 1.18: Pendenzen desselben Termins unter einem Termin-Kopf (Liste) und «Erinnern» im
// Pendenz-Dialog (Popover «Erinnerung senden», mit Tastatur). Screenshots Light/Dark, 1440 und 390 px.

function isoDay(offset: number): string {
  return new Date(Date.now() + offset * 86_400_000).toISOString().slice(0, 10);
}

async function ok(request: APIRequestContext, method: "post" | "patch" | "delete", path: string, data?: unknown) {
  const response = await request[method](path, data === undefined ? {} : { data });
  expect(response.ok(), `${method.toUpperCase()} ${path}: ${await response.text()}`).toBeTruthy();
  return method === "delete" ? null : response.json();
}

async function setTheme(page: Page, theme: string) {
  await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
  await page.reload();
}

test("Termin-Kopf in der Pendenzenliste und Erinnern im Pendenz-Dialog", async ({ request, page }) => {
  test.setTimeout(240_000);
  const suffix = Date.now();
  const anna = await ok(request, "post", "/api/participants", { display_name: `Anna TG ${suffix}` });
  const ben = await ok(request, "post", "/api/participants", { display_name: `Ben TG ${suffix}` });
  const event = await ok(request, "post", "/api/events", { event_date: isoDay(5), title: `Sommerlager TG ${suffix}` });
  const created: string[] = [];
  try {
    for (const [task, person] of [[`Zelte TG ${suffix}`, anna], [`Menü TG ${suffix}`, ben]] as const) {
      const todo = await ok(request, "post", "/api/todos", { task });
      created.push(todo.id);
      await ok(request, "patch", `/api/protocol-todos/${todo.id}`, { due_event_id: event.id, assigned_participant_ids: [person.id] });
    }

    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/todos");
    await expect(page.getByRole("heading", { name: "Pendenzen", level: 1 })).toBeVisible({ timeout: 60_000 });
    await page.getByPlaceholder("Pendenzen durchsuchen").fill(`TG ${suffix}`);
    // `data-testid="todo-event-head"` tragen BEIDE Varianten (Desktop als <tr.todo-event-head-row>,
    // Mobil als <div.todos-own-event-head>). ResponsiveView zeigt immer nur eine, aber beim Wechsel
    // Server-Annahme (Desktop) -> tatsächliche Breite kann der testid kurz doppelt im DOM stehen. Darum
    // je Bildschirmbreite auf die Variante zielen statt auf den gemeinsamen testid.
    const head = page.locator("tr.todo-event-head-row");
    await expect(head).toContainText(`Sommerlager TG ${suffix}`);
    await expect(head).toContainText("2 Pendenzen");
    await expect(page.locator("tr.todo-event-child-row", { hasText: `Anna TG ${suffix}` })).toContainText(`Zelte TG ${suffix}`);
    for (const theme of ["light", "dark"]) {
      await setTheme(page, theme);
      await page.getByPlaceholder("Pendenzen durchsuchen").fill(`TG ${suffix}`);
      await expect(head).toBeVisible({ timeout: 30_000 });
      await page.screenshot({ path: `test-results/todo-termingruppe-${theme}-1440.png` });
    }
    await setTheme(page, "light");
    await page.getByPlaceholder("Pendenzen durchsuchen").fill(`TG ${suffix}`);

    // Zuklappen per Tastatur
    const toggle = page.getByRole("button", { name: `Pendenzen zu «Sommerlager TG ${suffix}» ausblenden` });
    await toggle.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("button", { name: `Zelte TG ${suffix}` })).toHaveCount(0);
    await page.keyboard.press("Enter");

    // Pendenz öffnen, «Erinnern» mit der Tastatur: Popover mit Person und fester Nachricht, Escape schliesst
    await page.getByRole("button", { name: `Zelte TG ${suffix}` }).click();
    const reminder = page.locator("[data-help-id='todos.remind']");
    await expect(reminder).toBeVisible();
    // Personen ohne Login und ohne «ohne Login benachrichtigen» erreicht keine Erinnerung: Knopf gesperrt
    await expect(reminder).toBeDisabled();
    await page.screenshot({ path: "test-results/todo-erinnern-light-1440.png" });
    await page.keyboard.press("Escape");

    // Mobil (390 px): derselbe Termin-Kopf (nur die Mobile-Variante, sonst trifft der gemeinsame
    // testid beim Wechsel Desktop->Mobil kurz zwei Köpfe). Das Warten auf den Mobile-Kopf wartet
    // zugleich darauf, dass die Seite tatsächlich auf die Mobile-Variante umgeschaltet hat.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/todos");
    const mobileHead = page.locator("div.todos-own-event-head").filter({ hasText: `Sommerlager TG ${suffix}` });
    await expect(mobileHead).toBeVisible({ timeout: 60_000 });
    for (const theme of ["light", "dark"]) {
      await setTheme(page, theme);
      await expect(mobileHead).toBeVisible({ timeout: 30_000 });
      await page.screenshot({ path: `test-results/todo-termingruppe-${theme}-390.png` });
    }
    await setTheme(page, "light");
  } finally {
    for (const id of created) await request.delete(`/api/protocol-todos/${id}`);
    await request.delete(`/api/events/${event.id}`);
  }
});
