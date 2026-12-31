import { randomBytes } from "node:crypto";
import { expect, type APIRequestContext, type Browser, type BrowserContext, type Page } from "@playwright/test";

import { isolatedTest as createTest } from "./isolated-tenant";
import { openProtocol } from "./protocol-page";
import { renderPdf } from "./render-pdf";
import { confirmedRequest, confirmTenantStepUp } from "./step-up";

// 1.12.2, Berechtigungs-Konsistenz Klasse A: Wer etwas sehen darf, bekommt die nötigen Daten in
// knapper Form (Namen statt Kontaktdaten) oder einen ehrlichen Hinweis statt eines falschen
// Leerzustands. Rollen: «nur Sitzungen ansehen» (eigene Rolle), Standardrolle «Kassier», «Writer»
// und eine eigene Rolle ohne «Sitzungen ansehen». Bildschirmfotos Light/Dark, 1440/390 px.

// Eigener Mandant (isolated-tenant.ts): die Spec legt Rollen, Konten, Protokolle und Pendenzen an und
// braucht das Feature custom_roles - im geteilten Demo-Mandanten stellte eine frühere Spec Plan und
// Features um («Feature custom_roles nicht gebucht»).
const test = createTest("isolated-permission-display", { writer: true, features: ["custom_roles"] });

const PREFIX = process.env.DESIGN_SHOT_PREFIX ?? "perm-1122";
type Role = { id: string; system_key: string | null; permissions: string[] };

async function post(request: APIRequestContext, path: string, data: unknown, method: "post" | "put" | "patch" = "post") {
  const response = await request[method](path, { data });
  expect(response.ok(), `${method.toUpperCase()} ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}

async function shots(page: Page, name: string, reopen: (mobile: boolean) => Promise<void>) {
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width > 600 ? 1000 : 844 });
    await reopen(width < 600);
    await page.waitForTimeout(500);
    for (const theme of ["light", "dark"] as const) {
      await page.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      await page.screenshot({ path: `test-results/${PREFIX}-${name}-${theme}-${width}.png` });
    }
    await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
  }
}

// Protokoll am Desktop über openProtocol, mobil die eigene Ansicht (ohne Gliederung)
async function openProtocolAt(page: Page, protocolId: string, mobile: boolean) {
  if (!mobile) return openProtocol(page, protocolId);
  await page.goto(`/protocols/${protocolId}`);
  await expect(page.locator(".mobile-block").first()).toBeVisible({ timeout: 30_000 });
}

async function loginAs(browser: Browser, email: string, password: string): Promise<BrowserContext> {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const response = await context.request.post("/api/auth/login", { data: { email, password } });
  expect(response.ok(), await response.text()).toBeTruthy();
  return context;
}

test("Leser, Kassier und Writer sehen Namen und ehrliche Hinweise statt falscher Leerzustände", async ({ browser, tenant }) => {
  test.setTimeout(300_000);
  const adminContext = await tenant.newContext(browser, "admin");
  const admin = adminContext.request;
  const suffix = Date.now();
  const cleanup: Array<() => Promise<unknown>> = [];

  try {
    // Personen, Vorlage mit Anwesenheit und Bussenblock, ein offenes und ein abgeschlossenes Protokoll
    const anna = await post(admin, "/api/participants", { display_name: `Anna Rolle ${suffix}`, email: `anna-${suffix}@example.invalid` });
    const ben = await post(admin, "/api/participants", { display_name: `Ben Rolle ${suffix}` });
    cleanup.push(() => admin.delete(`/api/participants/${anna.id}`), () => admin.delete(`/api/participants/${ben.id}`));
    const template = await post(admin, "/api/templates", { name: `E2E Rechte ${suffix}`, protocol_number_pattern: "R-{n}", title_pattern: "Rechte {dd.mm.yyyy}", auto_create_next_protocol: false });
    await post(admin, `/api/templates/${template.id}/participants`, { participant_ids: [anna.id, ben.id] }, "put");
    const definition = await post(admin, "/api/element-definitions", {
      title: "Kasse und Anwesenheit",
      blocks: [
        { id: 1, title: "Anwesenheit", element_type_id: 9, render_type_id: 5, sort_index: 10, configuration_json: {} },
        { id: 2, title: "Bussen", element_type_id: 14, render_type_id: 5, sort_index: 20, configuration_json: {} },
        { id: 3, title: "Pendenzen", element_type_id: 2, render_type_id: 3, sort_index: 30, configuration_json: {} },
      ],
    });
    await post(admin, `/api/templates/${template.id}/elements`, { element_definition_id: definition.id, sort_index: 10 });
    // Klassifizierung (1.15, K3): ein Protokoll mit Bussen wird beim Abschliessen «vertraulich» und
    // Leser bis «intern» sähen es nicht mehr. Geprüft wird hier die Sicht auf ein «internes»
    // Protokoll: Ausnahme der Organisation und der Vorlage einschalten (frische Bestätigung + Faktor).
    const adminEmail = tenant.accounts.admin!.email;
    await confirmTenantStepUp(admin, adminEmail);
    const policy = await confirmedRequest(admin, adminEmail, "PUT", "/api/classification/policy", { data: { sensitive_internal_allowed: true } });
    expect(policy.ok(), await policy.text()).toBeTruthy();
    const exception = await confirmedRequest(admin, adminEmail, "PATCH", `/api/templates/${template.id}`, { data: { sensitive_content_internal: true } });
    expect(exception.ok(), await exception.text()).toBeTruthy();
    const today = new Date().toISOString().slice(0, 10);
    const open = await post(admin, "/api/protocols/from-template", { template_id: template.id, protocol_date: today, title: `E2E offen ${suffix}` });
    const closed = await post(admin, "/api/protocols/from-template", { template_id: template.id, protocol_date: today, title: `E2E fertig ${suffix}` });
    await post(admin, `/api/protocols/${closed.id}`, { status: "abgeschlossen" }, "patch");
    // Protokoll-PDF in der vollen Sicht (wie das Auto-PDF beim Abschliessen: alle Bussen, Kontostand)
    const fullExport = await renderPdf(admin, { protocol_id: closed.id, document_type: "protocol" });
    const event = await post(admin, "/api/events", { title: `E2E Höck ${suffix}`, event_date: today, organizer_ids: [anna.id] });
    cleanup.push(() => admin.delete(`/api/events/${event.id}`));

    // Konten: Kassier (Standardrolle), «nur Sitzungen ansehen», eigene Rolle ohne Sitzungen
    const roles: Role[] = await (await admin.get("/api/roles")).json();
    const standardKassier = roles.find((role) => role.system_key === "kassier")!; // rbac-ok: Testdaten auswählen
    // Die Standardrolle Kassier darf seit 1.15 vertrauliche Inhalte sehen und verlangt darum MFA beim
    // ersten Login; geprüft werden hier ihre Rechte - dieselben Rechte in einer Rolle bis «intern».
    // Seit 1.19 (Migration 2030) hat die Standardrolle «Kontaktdaten ansehen» samt «Personen ansehen»
    // (MFA/Passkey-Recht): geprüft wird weiter eine Kassen-Rolle ohne Personenrecht.
    const kassierPermissions = standardKassier.permissions.filter((key) => key !== "participants.read" && key !== "participants.contact_details");
    const kassierRole = await post(admin, "/api/roles", { name: `E2E Kassier ${suffix}`, permissions: kassierPermissions, max_classification: 1 });
    cleanup.push(() => admin.delete(`/api/roles/${kassierRole.id}`));
    const viewerRole = await post(admin, "/api/roles", { name: `E2E nur ansehen ${suffix}`, permissions: ["meetings.read", "files.read", "submissions.read", "submissions.review"] });
    const cashRole = await post(admin, "/api/roles", { name: `E2E nur Kasse ${suffix}`, permissions: ["finances.read", "todos.complete_own"] });
    cleanup.push(() => admin.delete(`/api/roles/${viewerRole.id}`), () => admin.delete(`/api/roles/${cashRole.id}`));
    const password = `Rechte-${randomBytes(12).toString("base64url")}-7q`;
    const accounts: Record<string, { email: string; id: string }> = {};
    for (const [key, roleId] of [["kassier", kassierRole.id], ["viewer", viewerRole.id], ["cash", cashRole.id]] as const) {
      const email = `perm-${key}-${suffix}@example.invalid`;
      const user = await post(admin, "/api/users", { first_name: key, last_name: "Rolle", display_name: `${key} Rolle ${suffix}`, email, password, login_enabled: true, role_ids: [roleId] });
      accounts[key] = { email, id: user.id };
      cleanup.unshift(() => admin.delete(`/api/users/${user.id}`));
    }

    // A-1: Kassier (ohne participants.*) sieht im offenen Protokoll die Anwesenheit mit Namen
    const kassier = await loginAs(browser, accounts.kassier.email, password);
    const roster = await (await kassier.request.get(`/api/protocols/${open.id}/attendance-roster`)).json();
    expect(roster.map((row: { display_name: string }) => row.display_name)).toEqual([`Anna Rolle ${suffix}`, `Ben Rolle ${suffix}`]);
    expect(JSON.stringify(roster)).not.toContain("example.invalid");
    expect((await kassier.request.get(`/api/templates/${template.id}/participants`)).status()).toBe(403);
    const kassierPage = await kassier.newPage();
    await openProtocol(kassierPage, open.id);
    const attendance = kassierPage.locator('.editor-block-card[data-block-type="attendance"]');
    await expect(attendance).toContainText(`Anna Rolle ${suffix}`);
    await expect(attendance).not.toContainText("0 Teilnehmende");
    await shots(kassierPage, "kassier-anwesenheit", (mobile) => openProtocolAt(kassierPage, open.id, mobile));
    // mobil (zuletzt aufgenommen): Anwesenheit mit Zählern statt 0/0/0
    await expect(kassierPage.locator(".mobile-attendance-card").first()).toBeVisible();

    // A-3/A-5: «nur Sitzungen ansehen» - Bussenblock mit Hinweis, Termin-Personen mit Namen
    const viewer = await loginAs(browser, accounts.viewer.email, password);
    expect((await viewer.request.get(`/api/protocols/${open.id}/attendance-roster`)).status()).toBe(404); // Entwurf
    const people = await (await viewer.request.get("/api/events/people")).json();
    expect(people.map((row: { display_name: string }) => row.display_name)).toContain(`Anna Rolle ${suffix}`);
    expect(JSON.stringify(people)).not.toContain("example.invalid");
    const viewerPage = await viewer.newPage();
    await openProtocol(viewerPage, closed.id);
    // Nutzerentscheid 1.12.2: abgeschlossene Protokolle sehen alle Leser vollständig - kein Rechte-Hinweis
    const fines = viewerPage.locator('.editor-block-card[data-block-type="fine_list"]');
    await expect(fines).toBeVisible();
    await expect(fines).not.toContainText("nur mit dem Recht");
    await shots(viewerPage, "leser-bussen", (mobile) => openProtocolAt(viewerPage, closed.id, mobile));

    // Auto-PDF eines abgeschlossenen Protokolls: in der Ablage normal lesbar, «PDF öffnen» liefert dasselbe
    const files = await (await viewer.request.get("/api/files?exclude_images=true&limit=200&sort_by=created_at&sort_dir=desc")).json();
    const exportItem = files.find((item: { id: string }) => item.id === fullExport.generated_file_id);
    expect(exportItem, "Export in der Ablage").toBeTruthy();
    expect(exportItem.document.view_restricted).toBe(false);
    expect(exportItem.document.pdf_url).not.toBeNull();
    const detail = await (await viewer.request.get(exportItem.document.detail_url)).json();
    expect(detail.view_restricted).toBe(false);
    expect(detail.versions.length).toBeGreaterThan(0);
    expect((await viewer.request.get(`/api/stored-files/${fullExport.generated_file_id}/content`)).ok()).toBeTruthy();
    const viewerPdf = await renderPdf(viewer.request, { protocol_id: closed.id, document_type: "protocol" });
    expect(viewerPdf.generated_file_id).toBe(fullExport.generated_file_id);
    const openExport = async (mobile: boolean) => {
      await viewerPage.goto("/files");
      if (mobile) await viewerPage.getByRole("button", { name: "Suchen", exact: true }).first().click();
      await viewerPage.getByPlaceholder("Dateien durchsuchen").first().fill(exportItem.original_name.replace(/\.pdf$/i, ""));
      const opener = viewerPage.locator(mobile ? "button, a" : ".files-tile-open, .table-row-link").filter({ hasText: exportItem.original_name.replace(/\.pdf$/i, "") }).first();
      await opener.click();
      await expect(viewerPage.getByRole("dialog").getByRole("link", { name: /herunterladen/i }).first()).toBeVisible();
    };
    await viewerPage.setViewportSize({ width: 1440, height: 1000 });
    await openExport(false);
    await expect(viewerPage.getByTestId("document-view-restricted")).toHaveCount(0);
    await expect(viewerPage.getByText("Verarbeitung fehlgeschlagen")).toHaveCount(0);
    // Tastatur: Escape schliesst den Dialog
    await viewerPage.keyboard.press("Escape");
    await expect(viewerPage.getByRole("dialog")).toHaveCount(0);
    await shots(viewerPage, "leser-export-ablage", openExport);

    // Nutzerentscheid 1.12.2: ohne «Sitzungen ansehen» zeigt «Meine Aufgaben» die eigenen Pendenzen
    // ohne Protokoll, mit Hinweis zu Protokoll-Pendenzen
    const ownTask = `E2E eigene Pendenz ${suffix}`;
    const own = await post(admin, "/api/todos", { task: ownTask, assigned_participant_id: accounts.cash.id });
    cleanup.unshift(() => admin.delete(`/api/protocol-todos/${own.id}`));
    const cash = await loginAs(browser, accounts.cash.email, password);
    const cashPage = await cash.newPage();
    await cashPage.goto("/my-tasks");
    await expect(cashPage.getByText(ownTask).first()).toBeVisible();
    await expect(cashPage.getByTestId("todos-protocol-permission-hint").first()).toBeVisible();
    await shots(cashPage, "ohne-sitzungen-meine-aufgaben", async () => {
      await cashPage.goto("/my-tasks");
      await expect(cashPage.getByText(ownTask).first()).toBeVisible();
    });

    // Nutzerentscheid 1.12.2: Warnung beim Zuweisen - eine Person ohne «Sitzungen ansehen» sieht die
    // Pendenz aus dem Protokoll nicht
    // Zuweisbar sind nur Personen der Vorlage
    await post(admin, `/api/templates/${template.id}/participants`, { participant_ids: [anna.id, ben.id, accounts.cash.id] }, "put");
    const elements = await (await admin.get(`/api/protocols/${open.id}/elements`)).json();
    const todoBlock = elements.flatMap((element: { blocks: { id: string; element_type_code: string }[] }) => element.blocks).find((block: { element_type_code: string }) => block.element_type_code === "todo");
    const protocolTask = `E2E Protokoll-Pendenz ${suffix}`;
    const protocolTodo = await post(admin, `/api/protocol-element-blocks/${todoBlock.id}/todos`, { task: protocolTask });
    await post(admin, `/api/protocol-todos/${protocolTodo.id}`, { assigned_participant_id: accounts.cash.id }, "patch");
    const writerTodoContext = await tenant.newContext(browser, "writer", { viewport: { width: 1440, height: 1000 } });
    const writerTodoPage = await writerTodoContext.newPage();
    await writerTodoPage.goto(`/todos?todo=${protocolTodo.id}`);
    const warning = writerTodoPage.getByRole("dialog").getByTestId("assignment-visibility-warning");
    await expect(warning).toContainText(/kann diese Pendenz mit den aktuellen Rechten nicht sehen|cannot see this task with the current permissions/); // Konto «writer» ggf. auf Englisch
    await expect(warning).toContainText(/Bitte eine Person mit Rollenverwaltung informieren|Please let someone who manages roles know/);
    for (const theme of ["light", "dark"] as const) {
      await writerTodoPage.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      await writerTodoPage.screenshot({ path: `test-results/${PREFIX}-zuweisen-warnung-${theme}-1440.png` });
    }
    // Mit Rollenverwaltung: Anleitung und Link zu den Rollen
    const adminTodoPage = await adminContext.newPage();
    await adminTodoPage.goto(`/todos?todo=${protocolTodo.id}`);
    const adminWarning = adminTodoPage.getByRole("dialog").getByTestId("assignment-visibility-warning");
    await expect(adminWarning).toContainText(/Sitzungen ansehen|View meetings/);
    await expect(adminWarning.getByRole("link", { name: /Rollen öffnen|Open roles/ })).toBeVisible();
    // mobil: dieselbe Warnung im Pendenzen-Blatt
    await writerTodoPage.setViewportSize({ width: 390, height: 844 });
    await writerTodoPage.goto(`/todos?todo=${protocolTodo.id}`);
    await expect(writerTodoPage.getByTestId("assignment-visibility-warning").first()).toBeVisible();
    for (const theme of ["light", "dark"] as const) {
      await writerTodoPage.evaluate((value) => document.documentElement.setAttribute("data-theme", value), theme);
      await writerTodoPage.screenshot({ path: `test-results/${PREFIX}-zuweisen-warnung-${theme}-390.png` });
    }
    await writerTodoContext.close();

    // A-8: Writer (ohne «Benutzer & Rollen verwalten») - Login-Adresse schreibgeschützt mit Hinweis
    const writerContext = await tenant.newContext(browser, "writer", { viewport: { width: 1440, height: 1000 } });
    const writerPage = await writerContext.newPage();
    await writerPage.goto(`/participants/${accounts.kassier.id}`);
    await writerPage.locator("#person-master").getByRole("button", { name: "Bearbeiten", exact: true }).click();
    // 1.13.1: gesperrt als statischer Wert (kein Eingabefeld, nicht fokussierbar), Hinweis als Beschreibung
    const email = writerPage.getByTestId("person-email-locked");
    await expect(email).toContainText(accounts.kassier.email);
    await expect(email).toHaveAccessibleDescription(/Benutzer & Rollen verwalten|Manage users & roles/);
    await expect(writerPage.locator("#person-email")).toHaveCount(0);
    await expect(writerPage.getByTestId("person-email-no-permission")).toBeVisible();
    await email.locator(".locked-field-value").click();
    await writerPage.keyboard.type("neu@example.invalid");
    await expect(email).not.toContainText("neu@example.invalid");
    await shots(writerPage, "writer-login-adresse", async () => {
      await writerPage.goto(`/participants/${accounts.kassier.id}`);
      await writerPage.locator("#person-master").getByRole("button", { name: "Bearbeiten", exact: true }).click();
      await expect(writerPage.getByTestId("person-email-no-permission")).toBeVisible();
    });

    for (const context of [kassier, viewer, cash, writerContext]) await context.close();
  } finally {
    for (const step of cleanup) await step().catch(() => undefined);
    await adminContext.close();
  }
});
