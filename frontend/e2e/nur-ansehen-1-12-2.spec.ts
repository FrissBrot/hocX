import { randomBytes } from "node:crypto";
import { test, expect, request as playwrightRequest, type APIRequestContext, type APIResponse, type Browser, type Page } from "@playwright/test";
import { authFiles } from "./auth";
import { confirmTenantStepUp } from "./step-up";

// 1.12.2: Konto mit «Sitzungen ansehen» und «Abgaben ansehen/prüfen», aber ohne «Entwürfe ansehen»
// und ohne «Abgaben verwalten».
// - Abgaben: kein falscher Hinweis «Keinem aktiven Link zugeordnet» (die Links lädt nur die
//   Verwaltung; der Zustand kommt jetzt als link_state vom Backend). Abgaben ohne Link zeigen ihn
//   weiterhin, aber ohne Aktionsknopf.
// - Anliegen: nur solche abgeschlossener Protokolle, kein Reiter «Offen».
// Screenshots Light/Dark bei 1440 und 390 px unter test-results/nur-ansehen-1-12-2/.

const SHOTS = "test-results/nur-ansehen-1-12-2";
const suffix = `${Date.now()}-${Math.round(Math.random() * 1e6)}`;

async function ok(response: APIResponse): Promise<{ id: string }> {
  expect(response.ok(), `${response.url()}: ${await response.text()}`).toBeTruthy();
  return response.status() === 204 ? { id: "" } : ((await response.json()) as { id: string });
}

async function setTheme(page: Page, theme: "light" | "dark") {
  await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
  await page.waitForTimeout(400);
}

test.describe.configure({ mode: "serial" });

test.describe("Nur ansehen (1.12.2)", () => {
  let admin: APIRequestContext;
  let member: APIRequestContext;
  let roleId: string | undefined;
  let userId: string | undefined;
  let linkId: string | undefined;
  let templateId: string | undefined;
  let standaloneTodoId: string | undefined;
  let foreignTodoId: string | undefined;
  const assignmentIds: string[] = [];
  const eventIds: string[] = [];
  const protocolIds: string[] = [];
  const okTitle = `E2E Mit Link ${suffix}`;
  const noLinkTitle = `E2E Ohne Link ${suffix}`;
  const openItem = `E2E Offenes Anliegen ${suffix}`;
  const doneItem = `E2E Behandeltes Anliegen ${suffix}`;
  const draftTodo = `E2E Pendenz aus Entwurf ${suffix}`;
  const standaloneTodo = `E2E Pendenz ohne Protokoll ${suffix}`;
  const foreignTodo = `E2E Fremde Pendenz ohne Protokoll ${suffix}`;

  async function memberPage(browser: Browser, width: number) {
    const context = await browser.newContext({ storageState: await member.storageState(), viewport: { width, height: 1000 } });
    return { context, page: await context.newPage() };
  }

  test.beforeAll(async () => {
    test.setTimeout(180_000);
    admin = await playwrightRequest.newContext({ baseURL: process.env.PLAYWRIGHT_BASE_URL, storageState: authFiles.admin });
    await confirmTenantStepUp(admin, process.env.E2E_USER_EMAIL ?? "admin@hocx.local");
    const role = await ok(await admin.post("/api/roles", {
      data: { name: `E2E Nur ansehen ${suffix}`, permissions: ["meetings.read", "submissions.read", "submissions.review"] },
    }));
    roleId = role.id;
    const password = `Rq7%-${randomBytes(12).toString("base64url")}-7q`;
    const email = `ansehen-${suffix}@example.invalid`;
    const user = await ok(await admin.post("/api/users", {
      data: { first_name: "Leserin", last_name: "Ohnerecht", display_name: `Leserin Ohnerecht ${suffix}`, email, password, login_enabled: true, role_ids: [roleId] },
    }));
    userId = user.id;
    member = await playwrightRequest.newContext({ baseURL: process.env.PLAYWRIGHT_BASE_URL });
    await ok(await member.post("/api/auth/login", { data: { email, password } }));

    // Abgaben: eine über einen unbefristeten Link erreichbar, eine ohne Link
    linkId = (await ok(await admin.post("/api/submission-links", { data: { name: `E2E Ansehen ${suffix}`, unlimited: true } }))).id;
    const tag = `e2e-ansehen-${suffix}`;
    const event = await ok(await admin.post("/api/events", {
      data: { event_date: new Date(Date.now() + 3 * 86_400_000).toISOString().slice(0, 10), title: `E2E Anlass ${suffix}`, tag },
    }));
    eventIds.push(event.id);
    for (const [title, links] of [[okTitle, [linkId]], [noLinkTitle, []]] as const) {
      const assignment = await ok(await admin.post("/api/submission-assignments", {
        data: {
          title, public_slug: `e2e-ansehen-${links.length}-${suffix}`, source_type: "events", tag_filter: tag,
          offset_days_before: 10, offset_days_after: 10, allowed_file_types: ["pdf"], max_files_per_element: 3,
          max_file_size_mb: 5, sort_order: "date", link_ids: links,
        },
      }));
      assignmentIds.push(assignment.id);
    }

    // Anliegen: eines in einem abgeschlossenen Protokoll, eines wartend für das nächste
    const templates = await (await admin.get("/api/templates")).json();
    const source = templates.find((item: { name: string }) => !item.name.startsWith("E2E")) ?? templates[0];
    templateId = (await ok(await admin.post(`/api/templates/${source.id}/duplicate`, { data: { name: `E2E Ansehen ${suffix}` } }))).id;
    const closed = await ok(await admin.post("/api/protocols/from-template", {
      data: { template_id: templateId, protocol_date: new Date(Date.now() - 7 * 86_400_000).toISOString().slice(0, 10), title: `E2E Ansehen zu ${suffix}` },
    }));
    protocolIds.push(closed.id);
    for (const status of ["vorbereitet", "durchgeführt"]) await ok(await admin.patch(`/api/protocols/${closed.id}`, { data: { status } }));
    await ok(await admin.post(`/api/protocols/${closed.id}/agenda-items`, { data: { title: doneItem } }));
    await ok(await admin.patch(`/api/protocols/${closed.id}`, { data: { status: "abgeschlossen" } }));
    await ok(await admin.post("/api/agenda-items", {
      data: { template_id: templateId, title: openItem, schedule: { kind: "next_meeting" } },
    }));

    // Pendenzen: eine aus einem offenen (künftigen) Protokoll, eine aus dem abgeschlossenen
    const open = await ok(await admin.post("/api/protocols/from-template", {
      data: { template_id: templateId, protocol_date: new Date(Date.now() + 9 * 86_400_000).toISOString().slice(0, 10), title: `E2E Ansehen offen ${suffix}` },
    }));
    protocolIds.push(open.id);
    await ok(await admin.post(`/api/protocols/${open.id}/quick-todos`, { data: { task: draftTodo } }));
    // Seit 1.14 sieht man Pendenzen ohne Protokoll nur zugewiesen/selbst erstellt (oder mit «Alle Pendenzen sehen»)
    standaloneTodoId = (await ok(await admin.post("/api/todos", { data: { task: standaloneTodo, assigned_participant_id: userId } }))).id;
    foreignTodoId = (await ok(await admin.post("/api/todos", { data: { task: foreignTodo } }))).id;
  });

  test.afterAll(async () => {
    for (const id of assignmentIds) await admin.delete(`/api/submission-assignments/${id}`).catch(() => {});
    for (const id of eventIds) await admin.delete(`/api/events/${id}`).catch(() => {});
    if (linkId) await admin.delete(`/api/submission-links/${linkId}`).catch(() => {});
    for (const id of protocolIds) await admin.delete(`/api/protocols/${id}`).catch(() => {});
    if (templateId) await admin.delete(`/api/templates/${templateId}`).catch(() => {});
    if (standaloneTodoId) await admin.delete(`/api/protocol-todos/${standaloneTodoId}`).catch(() => {});
    if (foreignTodoId) await admin.delete(`/api/protocol-todos/${foreignTodoId}`).catch(() => {});
    await member?.dispose();
    if (userId) await admin.delete(`/api/users/${userId}`).catch(() => {});
    if (roleId) await admin.delete(`/api/roles/${roleId}`).catch(() => {});
    await admin.dispose();
  });

  test("API: link_state ohne Links, Anliegen nur abgeschlossene", async () => {
    expect((await member.get("/api/submission-links")).status()).toBe(403);
    const assignments = await (await member.get("/api/submission-assignments")).json();
    const byTitle = new Map(assignments.map((item: { title: string; link_state: string }) => [item.title, item.link_state]));
    expect(byTitle.get(okTitle)).toBe("ok");
    expect(byTitle.get(noLinkTitle)).toBe("unassigned");

    const titles = (await (await member.get("/api/agenda-items")).json()).map((item: { title: string }) => item.title);
    expect(titles).toContain(doneItem);
    expect(titles).not.toContain(openItem);
    const adminTitles = (await (await admin.get("/api/agenda-items")).json()).map((item: { title: string }) => item.title);
    expect(adminTitles).toEqual(expect.arrayContaining([doneItem, openItem]));

    // Pendenzen (B-5): aus einem nicht abgeschlossenen Protokoll erst nach dem Abschluss
    const tasks = (await (await member.get("/api/todos?limit=500")).json()).map((item: { task: string }) => item.task);
    expect(tasks).toContain(standaloneTodo);
    expect(tasks).not.toContain(draftTodo);
    expect(tasks).not.toContain(foreignTodo);
    const adminTasks = (await (await admin.get("/api/todos?limit=500")).json()).map((item: { task: string }) => item.task);
    expect(adminTasks).toEqual(expect.arrayContaining([draftTodo, foreignTodo]));

    // Nächste Sitzung (B-4): nur als Termin, ohne Protokoll-Daten
    const sessions = await (await member.get("/api/protocols/upcoming-sessions")).json();
    expect(sessions.length).toBeGreaterThan(0);
    for (const session of sessions) {
      expect(session.protocol).toBeNull();
      expect(session.slot?.date).toBeTruthy();
    }
    expect(JSON.stringify(sessions)).not.toContain(`E2E Ansehen offen ${suffix}`);
  });

  test("Abgaben: kein falscher Link-Hinweis (Desktop und Smartphone)", async ({ browser }) => {
    for (const width of [1440, 390]) {
      const { context, page } = await memberPage(browser, width);
      await page.goto("/submission-assignments", { timeout: 30_000 });
      const okRow = page.locator(width === 1440 ? "article.subm-card" : ".mobile-list-row", { hasText: okTitle });
      await expect(okRow).toBeVisible({ timeout: 30_000 });
      await expect(okRow.getByText("Keinem aktiven Link zugeordnet")).toHaveCount(0);
      const noLinkRow = page.locator(width === 1440 ? "article.subm-card" : ".mobile-list-row", { hasText: noLinkTitle });
      await expect(noLinkRow.getByText(/Keinem aktiven Link zugeordnet/)).toBeVisible();
      // Nicht-Verwalter: kein Aktionsknopf
      await expect(page.getByRole("button", { name: "Link zuordnen" })).toHaveCount(0);
      for (const theme of ["light", "dark"] as const) {
        await setTheme(page, theme);
        await page.screenshot({ path: `${SHOTS}/abgaben-${width}-${theme}.png`, fullPage: true });
      }
      await context.close();
    }
  });

  test("Anliegen: nur abgeschlossene, kein Reiter «Offen», per Tastatur erreichbar", async ({ browser }) => {
    for (const width of [1440, 390]) {
      const { context, page } = await memberPage(browser, width);
      await page.goto("/agenda", { timeout: 30_000 });
      await expect(page.getByRole("heading", { name: "Anliegen", level: 1 })).toBeVisible({ timeout: 30_000 });
      await expect(page.getByText("Behandelte Anliegen aus abgeschlossenen Sitzungen", { exact: false })).toBeVisible();
      await expect(page.getByRole("row", { name: new RegExp(doneItem) })).toBeVisible();
      await expect(page.getByText(openItem)).toHaveCount(0);
      await expect(page.getByRole("tab", { name: /^Offen/ })).toHaveCount(0);
      await expect(page.getByRole("button", { name: /^Offen/ })).toHaveCount(0);
      if (width === 1440) {
        // Tastatur: Suchfeld per Tab erreichbar, Filter wirkt
        const search = page.locator(".list-filter-search input");
        await search.focus();
        await expect(search).toBeFocused();
        await page.keyboard.type("gibt-es-nicht");
        await expect(page.getByRole("row", { name: new RegExp(doneItem) })).toHaveCount(0);
        await search.fill("");
      }
      for (const theme of ["light", "dark"] as const) {
        await setTheme(page, theme);
        await page.screenshot({ path: `${SHOTS}/anliegen-${width}-${theme}.png`, fullPage: true });
      }
      await context.close();
    }
  });
});
