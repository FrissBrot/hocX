import { expect, type APIRequestContext } from "@playwright/test";
import { isolatedTest as createTest } from "./isolated-tenant";
import { fill, noPermissionKeys, openHome, resetLayout, shot, SHOTS, texts, titles } from "./dashboard-page";

// Übersicht mit Widgets (Dashboard-System 1.12): je Rolle Schwerpunkt und Widgets, Anpassen nur
// mit der Tastatur (Leitung), Schnellaktionen im «+» der unteren Navigation (390 px).
// Texte aus den Katalogen der Sprache des Kontos. Screenshots hell/dunkel, 1440/390 nach
// test-results/dashboard-shots. Der Admin-Teil steht in setup-settings.spec.ts: er ändert
// Schwerpunkt und Layout desselben Admins wie die Einrichtungskarte (Dateien laufen parallel).

// Eigener Mandant (isolated-tenant.ts): Writer-Layout und Live-Aktualisierungen gehörten sonst dem
// gemeinsamen Demo-Konto, das security-devices, known-device-relogin und session-switch-history
// parallel ab- und anmelden (Anpassen-Modus brach ab).
const test = createTest("isolated-dashboard-widgets", { writer: true, reader: true });

test.describe("Übersicht · Mitglied", () => {
  test.use({ role: "reader" });

  test("Schwerpunkt Mitglied ohne fremde Widgets", async ({ page }) => {
    test.setTimeout(120_000);
    await openHome(page, 1440);
    const { d, mobile, w } = await texts(page);
    await expect(page.getByRole("heading", { name: w("session") })).toBeVisible();
    await expect(page.getByRole("heading", { name: w("todos") })).toBeVisible();
    await expect(page.getByRole("heading", { name: w("org") })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: w("access") })).toHaveCount(0);
    await expect(page.getByRole("tablist", { name: d.focusLabel })).toHaveCount(0);
    await noPermissionKeys(page);
    await shot(page, "mitglied");
    await openHome(page, 390);
    // Ohne Schnellaktionen kein «+» in der unteren Navigation
    await expect(page.getByRole("button", { name: mobile.tabs.quickActions })).toHaveCount(0);
    await shot(page, "mitglied");
  });
});

test.describe("Übersicht · Leitung", () => {
  test.use({ role: "writer" });

  test("Anpassen nur mit der Tastatur und Schnellaktionen unten auf dem Smartphone", async ({ page }) => {
    test.setTimeout(180_000);
    await resetLayout(page);
    await openHome(page, 1440);
    const { d, common, mobile, w } = await texts(page);
    await expect(page.getByRole("heading", { name: w("session") })).toBeVisible();
    await expect(page.getByRole("heading", { name: w("drafts") })).toBeVisible();
    await expect(page.getByRole("button", { name: new RegExp(d.quickActions.new_protocol) }).first()).toBeVisible();
    await noPermissionKeys(page);
    await shot(page, "leitung");

    // Tastatur: «Anpassen» fokussieren und mit Enter öffnen
    await page.getByRole("button", { name: d.customize.button, exact: true }).focus();
    await page.keyboard.press("Enter");
    const done = page.getByRole("button", { name: d.customize.done, exact: true });
    await expect(done).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("heading", { name: d.customize.addTitle })).toBeVisible();
    await shot(page, "leitung-anpassen");

    // «Meine Pendenzen» per Enter nach vorne, «Termine & Fristen» per Leertaste ausblenden
    const steps = (await titles(page).allInnerTexts()).indexOf(w("todos"));
    expect(steps).toBeGreaterThan(0);
    const moveUp = page.getByRole("button", { name: fill(common.keyboard.moveUp, { name: w("todos") }) });
    // Auf Zustand warten statt 180 s auf den Knopf: fiel der Anpassen-Modus zwischenzeitlich weg
    // (Neuaufbau der Übersicht, Entwurf verloren), wieder per Tastatur öffnen
    await expect(async () => {
      if (!(await moveUp.isVisible())) {
        const customize = page.getByRole("button", { name: d.customize.button, exact: true });
        if (await customize.isVisible()) {
          test.info().annotations.push({ type: "anpassen-modus-verloren", description: "Anpassen-Modus erneut geöffnet" });
          await customize.focus();
          await page.keyboard.press("Enter");
        }
      }
      await expect(moveUp).toBeVisible({ timeout: 3_000 });
    }).toPass({ timeout: 30_000 });
    await moveUp.focus();
    for (let step = 0; step < steps; step += 1) {
      await page.keyboard.press("Enter");
      // Der Fokus bleibt auf dem Knopf der verschobenen Zeile (ReorderButtons)
      await expect(page.locator(":focus")).toHaveAttribute("aria-label", new RegExp(w("todos")));
    }
    await page.getByRole("button", { name: fill(d.customize.hide, { title: w("agenda") }) }).focus();
    await page.keyboard.press("Space");
    await expect(page.getByRole("button", { name: fill(d.customize.add, { title: w("agenda") }) })).toBeVisible();

    // Speichern mit Enter auf «Fertig»
    await done.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("button", { name: d.customize.button, exact: true })).toBeVisible();
    await expect(titles(page).first()).toHaveText(w("todos"));
    await expect(page.getByRole("heading", { name: w("agenda") })).toHaveCount(0);

    // Bleibt nach dem Neuladen (persönliches Layout)
    await page.reload();
    await expect(titles(page).first()).toHaveText(w("todos"));

    // Smartphone: eine Spalte, Schnellaktionen im «+» der bestehenden unteren Navigation
    await openHome(page, 390);
    const quick = page.getByRole("button", { name: mobile.tabs.quickActions });
    await expect(quick).toBeVisible();
    await expect(page.locator(".mobile-tabbar")).toHaveCount(1);
    await quick.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("menuitem", { name: d.quickActions.new_protocol })).toBeVisible();
    await page.keyboard.press("Escape");
    await shot(page, "leitung");

    // Anpassen auf dem Smartphone: Liste im Sheet, Standard wiederherstellen
    await page.getByRole("button", { name: d.customize.button, exact: true }).click();
    const sheet = page.getByRole("dialog", { name: d.customize.mobileTitle });
    await expect(sheet).toBeVisible();
    await shot(page, "leitung-anpassen", sheet);
    await sheet.getByRole("button", { name: d.customize.reset }).click();
    await page.getByRole("button", { name: d.customize.reset }).last().click();
    await expect(sheet).toHaveCount(0);
    await expect(page.getByRole("heading", { name: w("agenda") })).toBeVisible();
    await resetLayout(page);
  });
});

// Widgets «Meine Pendenzen» und «Termine & Fristen» nach Design 6accd39c2348 (1.13): Gruppen nach
// Fälligkeit bzw. Woche, Datumskachel, Abhaken mit «Rückgängig» nur per Tastatur. Testdaten legt
// der Admin an (eine überfällige Pendenz für die Leitung, ein Termin übermorgen) und räumt sie weg.
test.describe("Übersicht · Pendenzen und Termine (1.13)", () => {
  test.use({ role: "writer" });
  let admin: APIRequestContext;
  const isoDay = (offset: number) => new Date(Date.now() + offset * 86_400_000).toISOString().slice(0, 10);

  test.beforeAll(async ({ tenant }) => {
    admin = await tenant.api("admin");
  });

  test("Gruppen, Datumskachel und Abhaken mit Rückgängig per Tastatur", async ({ page }) => {
    test.setTimeout(150_000);
    const suffix = Date.now();
    const task = `E2E Widget-Pendenz ${suffix}`;
    const eventTitle = `E2E Widget-Termin ${suffix}`;
    const writerId = (await (await page.request.get("/api/auth/session")).json()).user.id as string;
    const todo = await admin.post("/api/todos", { data: { task, assigned_participant_id: writerId } });
    expect(todo.status(), await todo.text()).toBe(201);
    const todoId = (await todo.json()).id as string;
    const due = await admin.patch(`/api/protocol-todos/${todoId}`, { data: { due_date: isoDay(-2) } });
    expect(due.ok(), await due.text()).toBeTruthy();
    const event = await admin.post("/api/events", { data: { title: eventTitle, event_date: isoDay(2) } });
    expect(event.ok(), await event.text()).toBeTruthy();
    const eventId = (await event.json()).id as string;
    // Einzelabgabe mit eigener Frist je Element (1.13): «Gruppe Bär» in 3 Tagen, «Gruppe Wolf» ohne Frist
    const link = await admin.post("/api/submission-links", { data: { name: `E2E Widget-Link ${suffix}` } });
    expect(link.ok(), await link.text()).toBeTruthy();
    const linkId = (await link.json()).id as string;
    const assignmentTitle = `E2E Widget-Abgabe ${suffix}`;
    const assignment = await admin.post("/api/submission-assignments", {
      data: {
        title: assignmentTitle, public_slug: `e2e-widget-${suffix}`, source_type: "manual", link_ids: [linkId],
        manual_elements: [{ name: "Gruppe Bär", window_end: isoDay(3) }, { name: "Gruppe Wolf" }],
      },
    });
    expect(assignment.ok(), await assignment.text()).toBeTruthy();
    const assignmentId = (await assignment.json()).id as string;
    try {
      await resetLayout(page);
      await openHome(page, 1440);
      const { d, w } = await texts(page);
      const todos = page.locator('[data-widget="todos"]');
      const agenda = page.locator('[data-widget="agenda"]');
      await expect(todos.getByRole("heading", { name: w("todos") })).toBeVisible();
      // Überfällige Pendenz steht in der Gruppe «Überfällig», Kopf zählt offen/überfällig
      await expect(todos.locator(".dash-group-bad")).toHaveText(d.timeline.groups.overdue);
      await expect(todos.locator(".dash-count")).toBeVisible();
      const row = todos.locator(".dash-todo", { hasText: task });
      await expect(row.locator(".dash-due-bad")).toBeVisible();
      // Termin übermorgen mit Datumskachel (bei einem zweiten Termin am selben Tag bewusst verborgen)
      const eventRow = agenda.locator(".dash-event", { hasText: eventTitle });
      await expect(eventRow).toBeVisible();
      await expect(eventRow.locator(".dash-date-tile")).toHaveCount(1);
      // Frist des Elements als eigene Zeile mit Fortschritt und Link zur Abgabe
      const elementRow = agenda.locator(".dash-event", { hasText: fill(d.timeline.deadlineElementTitle, { title: assignmentTitle, element: "Gruppe Bär" }) });
      await expect(elementRow).toBeVisible();
      await expect(elementRow.getByRole("link")).toHaveAttribute("href", `/submission-assignments?assignment=${assignmentId}`);
      await expect(agenda.locator(".dash-event", { hasText: "Gruppe Wolf" })).toHaveCount(0);
      await noPermissionKeys(page);
      await shot(page, "widgets-1-13");
      await todos.screenshot({ path: `${SHOTS}/widget-todos-1440.png` });
      await agenda.screenshot({ path: `${SHOTS}/widget-agenda-1440.png` });

      // Tastatur: Haken fokussieren, Leertaste hakt ab, «Rückgängig» per Tab und Enter
      const check = row.getByRole("checkbox", { name: fill(d.todoCheck, { task }) });
      await check.focus();
      await page.keyboard.press("Space");
      await expect(check).toHaveAttribute("aria-checked", "true");
      const status = todos.getByRole("status");
      await expect(status).toContainText(task);
      await shot(page, "widgets-1-13-abgehakt");
      const undo = status.getByRole("button", { name: fill(d.timeline.undoAria, { task }) });
      await undo.focus();
      await page.keyboard.press("Enter");
      await expect(check).toHaveAttribute("aria-checked", "false");
      await expect(todos.getByRole("status")).toHaveCount(0);
      // Nach dem Neuladen weiter offen (Rückgängig hat den Server-Status zurückgesetzt)
      await page.reload();
      await expect(page.locator('[data-widget="todos"] .dash-todo', { hasText: task }).getByRole("checkbox")).toHaveAttribute("aria-checked", "false");

      // Smartphone: eine Spalte, Kategorie und Zeitraum ausgeblendet, keine seitliche Scrollleiste
      await openHome(page, 390);
      await expect(page.locator('[data-widget="todos"] .dash-todo', { hasText: task })).toBeVisible();
      await shot(page, "widgets-1-13");
    } finally {
      await admin.patch(`/api/protocol-todos/${todoId}`, { data: { todo_status_id: 4 } });
      await admin.delete(`/api/events/${eventId}`);
      await admin.delete(`/api/submission-assignments/${assignmentId}`);
      await admin.delete(`/api/submission-links/${linkId}`);
    }
  });
});
