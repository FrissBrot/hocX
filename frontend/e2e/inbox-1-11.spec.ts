import { test, expect, request as playwrightRequest, type APIRequestContext } from "@playwright/test";
import { authFiles } from "./auth";

// Benachrichtigungen in der App (1.11): eine Pendenz, die jemand anderes zuweist, erscheint in der
// Glocke; per Tastatur öffnen führt zur Pendenz und markiert sie gelesen. Öffnet die Person die
// Pendenz direkt (Link aus der Mail), ist die Benachrichtigung ebenfalls gelesen.

type InboxItem = { id: string; kind: string; subject_ref: string; title: string; read: boolean };

const baseURL = process.env.PLAYWRIGHT_BASE_URL;
// Die Testkonten haben unterschiedliche UI-Sprachen: Texte in Deutsch oder Englisch erkennen
const BELL = /^(Benachrichtigungen|Notifications), \d+ (ungelesen|unread)$/;
const TITLE = /^(Benachrichtigungen|Notifications)$/;
const UNREAD_TAB = /^(Ungelesen|Unread)/;

async function api(storageState: string): Promise<APIRequestContext> {
  return playwrightRequest.newContext({ baseURL, storageState, extraHTTPHeaders: { Origin: new URL(baseURL ?? "http://localhost").origin } });
}

async function assignTodoToWriter(admin: APIRequestContext, writerId: string, task: string): Promise<string> {
  const created = await admin.post("/api/todos", { data: { task, assigned_participant_id: writerId } });
  expect(created.status(), await created.text()).toBe(201);
  return (await created.json()).id as string;
}

async function inboxItem(writer: APIRequestContext, todoId: string): Promise<InboxItem | undefined> {
  const list = await (await writer.get("/api/inbox?limit=50")).json();
  return (list.items as InboxItem[]).find((item) => item.subject_ref === todoId);
}

test.describe("Benachrichtigungen in der App", () => {
  let admin: APIRequestContext;
  let writer: APIRequestContext;
  let writerId: string;

  test.beforeAll(async () => {
    admin = await api(authFiles.admin);
    writer = await api(authFiles.writer);
    writerId = (await (await writer.get("/api/auth/session")).json()).user.id;
  });

  test.afterAll(async () => {
    await admin.dispose();
    await writer.dispose();
  });

  test("Glocke per Tastatur: Benachrichtigung öffnen führt zur Pendenz und ist danach gelesen", async ({ browser }) => {
    const task = `E2E Glocke ${Date.now()}`;
    const todoId = await assignTodoToWriter(admin, writerId, task);
    expect((await inboxItem(writer, todoId))?.read).toBe(false);

    const context = await browser.newContext({ storageState: authFiles.writer });
    const page = await context.newPage();
    await page.goto("/");
    const bell = page.getByRole("button", { name: BELL });
    await expect(bell).toBeVisible();

    // Tastatur: Glocke fokussieren, Enter öffnet, Escape schliesst und lässt den Fokus auf der Glocke
    await bell.focus();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog", { name: TITLE });
    await expect(dialog).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(bell).toBeFocused();

    await page.keyboard.press("Enter");
    // Fuss wie im Design (1.12): «Alle Benachrichtigungen» als Rahmenknopf, Zahnrad zu den Einstellungen
    await expect(dialog.getByRole("link", { name: /^(Alle Benachrichtigungen|All notifications)$/ })).toHaveAttribute("href", "/notifications");
    await expect(dialog.getByRole("link", { name: /^(Einstellungen für Benachrichtigungen|Notification settings)$/ })).toHaveAttribute("href", "/profile/notifications");
    const entry = dialog.getByRole("link", { name: new RegExp(`(Neue Pendenz|New task): ${task}`) });
    await expect(entry).toBeVisible();
    await entry.focus();
    await page.keyboard.press("Enter");

    await expect(page).toHaveURL(new RegExp(`/todos\\?todo=${todoId}`));
    // Die Pendenz ist offen (Bearbeiten-Dialog)
    await expect(page.getByRole("dialog").getByRole("textbox").first()).toBeVisible();
    await expect.poll(async () => (await inboxItem(writer, todoId))?.read).toBe(true);
    await context.close();
  });

  test("Pendenz direkt öffnen (Link aus der Mail) markiert die Benachrichtigung gelesen", async ({ browser }) => {
    const task = `E2E Direkt ${Date.now()}`;
    const todoId = await assignTodoToWriter(admin, writerId, task);
    expect((await inboxItem(writer, todoId))?.read).toBe(false);

    const context = await browser.newContext({ storageState: authFiles.writer });
    const page = await context.newPage();
    await page.goto(`/todos?todo=${todoId}`);
    await expect(page.getByRole("dialog").getByRole("textbox").first()).toBeVisible();
    await expect.poll(async () => (await inboxItem(writer, todoId))?.read).toBe(true);

    // Seite «Benachrichtigungen»: Filter «Ungelesen» in der URL, der Eintrag steht dort nicht mehr
    await page.goto("/notifications?unread=1");
    await expect(page.getByRole("heading", { level: 1, name: TITLE })).toBeVisible();
    await expect(page.getByRole("tab", { name: UNREAD_TAB })).toHaveAttribute("aria-selected", "true");
    await expect(page.locator(".inbox-row", { hasText: task })).toHaveCount(0);

    // Alle Einträge: Zeilenaktion als Rahmenknopf rechts, Teil des Zeilenlinks (ein Tab-Halt)
    await page.goto("/notifications");
    const row = page.locator(".inbox-row", { hasText: task });
    await expect(row).toHaveCount(1);
    const rowLink = row.locator("a.inbox-row-main");
    await expect(rowLink.locator(".inbox-row-action")).toBeVisible();
    await rowLink.focus();
    await page.keyboard.press("Tab");
    await expect(row.locator(".inbox-row-toggle")).toBeFocused();
    await context.close();
  });
});
