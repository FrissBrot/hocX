import { test, expect, request as playwrightRequest, type APIRequestContext, type Page } from "@playwright/test";

import { authFiles } from "./auth";

// Bussen-Vorschau im Dialog «Pendenz bearbeiten» (1.11, Design «hocX Pendenz Busse Vorschau»):
// Karte unter der Regel mit drei Zuständen - noch nicht verspätet, läuft, eingefroren.
// Screenshots je Zustand Light/Dark, 1440 (Dialog) und 390 px (Mobile-Sheet) nach test-results/.

const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;

function isoDay(offset: number): string {
  // Kalendertag in Zürich (wie das Backend), nicht in UTC
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Zurich", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  const [year, month, day] = parts.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day + offset)).toISOString().slice(0, 10);
}

async function ok(request: APIRequestContext, method: "post" | "patch" | "put", url: string, data?: unknown) {
  const response = await request[method](url, data === undefined ? {} : { data });
  expect(response.ok(), `${method.toUpperCase()} ${url}: ${await response.text()}`).toBeTruthy();
  return response.status() === 204 ? null : response.json();
}

async function setTheme(page: Page, theme: string) {
  await page.evaluate((value) => localStorage.setItem("hocx-theme", value), theme);
  await page.reload();
}

function dialogOf(page: Page) {
  return page.locator(".todo-edit-modal, .mobile-sheet").last();
}

async function openTodo(page: Page, task: string, done = false) {
  const statusFilter = page.locator(".filter-tabs-option, .mobile-segment").filter({ hasText: /^Erledigt/ }).first();
  await expect(statusFilter).toBeVisible({ timeout: 60_000 });
  if (done) await statusFilter.click();
  if ((page.viewportSize()?.width ?? 1440) > 640) await page.getByPlaceholder("Pendenzen durchsuchen").first().fill(task);
  await expect(async () => {
    if (!(await dialogOf(page).isVisible())) await page.getByText(task, { exact: true }).first().click({ timeout: 5_000 });
    await expect(dialogOf(page)).toBeVisible({ timeout: 5_000 });
  }).toPass({ timeout: 60_000 });
}

test.describe.configure({ mode: "serial" });

test("Pendenz: Bussen-Vorschau mit Stufen in drei Zuständen", async ({ request, page, browser }) => {
  test.setTimeout(480_000);
  const suffix = Date.now();
  const tag = `busse-vorschau-${suffix}`;
  const platform = await playwrightRequest.newContext({ baseURL, storageState: authFiles.platformAdmin, extraHTTPHeaders: { Origin: origin } });
  const session = await (await request.get("/api/auth/session")).json();
  const tenantId: string = session.current_tenant.id;
  const featuresBefore: string[] = session.current_tenant.enabled_features;
  const cleanup: (() => Promise<unknown>)[] = [];
  try {
    if (!featuresBefore.includes("todo_fines") || !featuresBefore.includes("finance")) {
      await ok(platform, "put", `/api/admin/tenants/${tenantId}/features`, { enabled_codes: [...new Set([...featuresBefore, "finance", "todo_fines"])] });
      cleanup.push(() => platform.put(`/api/admin/tenants/${tenantId}/features`, { data: { enabled_codes: featuresBefore } }));
    }
    const anna = await ok(request, "post", "/api/participants", { display_name: `Noé Vorschau ${suffix}` });
    cleanup.push(() => request.delete(`/api/participants/${anna.id}`));
    const tariff = await ok(request, "post", "/api/todo-fines/tariffs", { name: `Standardtarif ${String(suffix).slice(-4)}` });
    cleanup.push(() => request.delete(`/api/todo-fines/tariffs/${tariff.id}`));
    await ok(request, "put", `/api/todo-fines/tariff-members/${anna.id}`, { tariff_group_id: tariff.id });
    // Regel nur für den Tag dieser Spec: CHF 5.00 ab dem ersten Tag, + 2.00 je volle 2 Tage
    const rule = await ok(request, "post", "/api/todo-fines/rules", {
      name: `Vorschau ${suffix}`, applies_from: isoDay(-30), interval_days: 2, split_mode: "each",
      filter: { tags: [tag] }, rates: [{ tariff_group_id: tariff.id, base_amount: 5, interval_amount: 2 }],
    });
    cleanup.push(() => request.delete(`/api/todo-fines/rules/${rule.id}`));

    const makeTodo = async (label: string, due: number) => {
      const todo = await ok(request, "post", "/api/todos", { task: `${label} ${suffix}`, tags: [tag] });
      cleanup.push(() => request.delete(`/api/protocol-todos/${todo.id}`));
      await ok(request, "patch", `/api/protocol-todos/${todo.id}`, { due_date: isoDay(due), assigned_participant_ids: [anna.id] });
      return todo as { id: string; task: string };
    };
    const upcoming = await makeTodo("Inserat bald", 3);
    const running = await makeTodo("Inserat läuft", -5);
    const frozen = await makeTodo("Inserat erledigt", -3);
    await ok(request, "patch", `/api/protocol-todos/${frozen.id}`, { todo_status_id: 3 });
    const todos: { id: string; todo_status_code: string }[] = await (await request.get("/api/todos?limit=500")).json();
    expect(todos.find((item) => item.id === frozen.id)?.todo_status_code).toBe("done");

    // API: dieselbe Rechnung wie das Einfrieren (Details in backend/tests/test_todo_fine_preview.py)
    const runningFine = await (await request.get(`/api/protocol-todos/${running.id}/fine`)).json();
    expect(runningFine.fine_preview).toMatchObject({ state: "running", days_late: 5, amount: 9 });
    const frozenFine = await (await request.get(`/api/protocol-todos/${frozen.id}/fine`)).json();
    expect(frozenFine.fine_preview).toMatchObject({ state: "frozen", days_late: 3, amount: 7 });

    const cases = [
      { name: "upcoming", todo: upcoming, done: false, state: "Noch nicht verspätet", head: /Erste Busse am/, amount: "CHF 5.00", foot: "Steigt weiter, bis die Pendenz erledigt ist.", steps: 4 },
      { name: "running", todo: running, done: false, state: "Läuft · 5 Tage", head: /Stand heute,/, amount: "CHF 9.00", foot: "Beim Erledigen wird der Betrag eingefroren.", steps: 5 },
      { name: "frozen", todo: frozen, done: true, state: "Eingefroren", head: /Erledigt am .*, 3 Tage zu spät/, amount: "CHF 7.00", foot: "Ändern kann nur, wer Finanzen verwaltet.", steps: 0 },
    ];

    // ── 1440: Dialog «Pendenz bearbeiten» ──────────────────────────────────────────────────
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/todos");
    for (const item of cases) {
      for (const theme of ["light", "dark"]) {
        await setTheme(page, theme);
        await openTodo(page, item.todo.task, item.done);
        const card = dialogOf(page).getByRole("region", { name: "Bussen-Vorschau" });
        await expect(card).toBeVisible({ timeout: 30_000 });
        await expect(card.getByText(item.state, { exact: true })).toBeVisible();
        await expect(card.getByText(item.head)).toBeVisible();
        await expect(card.getByText(item.amount, { exact: true }).first()).toBeVisible();
        await expect(card).toContainText(item.foot);
        await expect(card.getByRole("listitem")).toHaveCount(item.steps);
        await expect(dialogOf(page).getByText("Nicht verspätet.")).toHaveCount(0);
        if (item.name === "running") await expect(card.locator("li[aria-current='step']")).toContainText("CHF 11.00");
        await card.scrollIntoViewIfNeeded();
        await dialogOf(page).screenshot({ path: `test-results/todo-fine-preview/${item.name}-${theme}-1440.png` });
        await page.keyboard.press("Escape");
        await expect(dialogOf(page)).toBeHidden();
      }
    }
    await setTheme(page, "light");

    // Tastatur: Regel-Menü öffnen und schliessen, die Karte bleibt und ist kein Tab-Stopp
    await openTodo(page, upcoming.task);
    const ruleButton = dialogOf(page).locator(".todo-fine-rule-button");
    await ruleButton.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("menu", { name: "Regel für die Busse" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("menu", { name: "Regel für die Busse" })).toBeHidden();
    await expect(dialogOf(page).getByRole("region", { name: "Bussen-Vorschau" })).toBeVisible();
    expect(await dialogOf(page).getByRole("region", { name: "Bussen-Vorschau" }).locator("a, button, input, [tabindex]").count()).toBe(0);
    await page.keyboard.press("Escape");

    // ── 390: Mobile-Sheet (nur anzeigen) ──────────────────────────────────────────────────
    const narrow = await browser.newPage({ storageState: authFiles.admin, viewport: { width: 390, height: 844 } });
    try {
      await narrow.goto("/todos");
      for (const item of cases) {
        for (const theme of ["light", "dark"]) {
          await setTheme(narrow, theme);
          await openTodo(narrow, item.todo.task, item.done);
          const card = dialogOf(narrow).getByRole("region", { name: "Bussen-Vorschau" });
          await expect(card).toBeVisible({ timeout: 30_000 });
          await expect(card.getByText(item.state, { exact: true })).toBeVisible();
          await card.scrollIntoViewIfNeeded();
          await narrow.screenshot({ path: `test-results/todo-fine-preview/${item.name}-${theme}-390.png` });
          expect.soft(await narrow.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
          await narrow.keyboard.press("Escape");
          await expect(dialogOf(narrow)).toBeHidden();
        }
      }
      await setTheme(narrow, "light");
    } finally {
      await narrow.close();
    }
  } finally {
    await page.evaluate(() => localStorage.setItem("hocx-theme", "light")).catch(() => undefined);
    // rückwärts: Pendenzen, Regel, Tarif, Person, zuletzt die Features
    for (const step of cleanup.reverse()) await step().catch(() => undefined);
    await platform.dispose();
  }
});
