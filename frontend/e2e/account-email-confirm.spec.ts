import { randomBytes } from "node:crypto";
import { expect, test, type Page, type Route } from "@playwright/test";
import { withTenantStepUp } from "./step-up";

// Login-Adressen erst nach Bestätigung (hocX 1.10, backend/app/notifications/account.py).
// Im E2E-Stack gibt es keinen Mailversand und keinen Mail-Empfang: die Bestätigungsseite und die
// Anzeige «ausstehend» auf der Personenseite werden deshalb mit beantworteten /api-Aufrufen geprüft.
// Den echten Ablauf im Backend (Token gehasht, 24 h, Konflikt nur für die bestätigende Person,
// identische Antwort an die Verwaltung) prüft backend/tests/test_account_email_confirm.py.

const json = (route: Route, status: number, body: unknown) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

async function mockConfirm(page: Page, available: boolean) {
  const preview = { purpose: "email_change", display_name: "Berta Beispiel", email: "berta.neu@example.invalid", tenant_name: "Musterverein Seeland", email_available: available };
  await page.route("**/api/auth/account-link/preview", (route) => json(route, 200, preview));
  await page.route("**/api/auth/account-link/confirm", (route) => json(route, 200, { purpose: "email_change", email: preview.email }));
}

test.describe("Bestätigungsseite ohne Anmeldung", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("neue Login-E-Mail mit der Tastatur bestätigen", async ({ page }) => {
    await mockConfirm(page, true);
    await page.goto("/auth/confirm-email#token=e2e-token");
    await expect(page.getByRole("heading", { name: "Neue Login-E-Mail bestätigen" })).toBeVisible();
    await expect(page).toHaveURL(/\/auth\/confirm-email$/); // Token sofort aus der Adresszeile
    const confirm = page.getByRole("button", { name: "Bestätigen", exact: true });
    // Tastaturschritt: per Tab zum Knopf, Enter bestätigt
    for (let i = 0; i < 10 && !(await confirm.evaluate((element) => element === document.activeElement)); i += 1) {
      await page.keyboard.press("Tab");
    }
    await expect(confirm).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("heading", { name: "Login-E-Mail geändert" })).toBeVisible();
    await expect(page.getByText("berta.neu@example.invalid")).toBeVisible();
  });

  test("vergebene Adresse: klare Meldung nur für die Person mit dem Link", async ({ page }) => {
    await mockConfirm(page, false);
    await page.goto("/auth/confirm-email#token=e2e-token");
    await expect(page.getByRole("heading", { name: "Diese Adresse ist schon vergeben" })).toBeVisible();
    // Neben der Meldung gibt es den Routen-Ansager von Next (ebenfalls role=alert)
    await expect(page.getByRole("alert").filter({ hasText: "Musterverein Seeland" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Bestätigen", exact: true })).toHaveCount(0);
  });

  test("Einladung an eine vergebene Adresse: Meldung statt Passwortformular", async ({ page }) => {
    await page.route("**/api/auth/account-link/preview", (route) =>
      json(route, 200, { purpose: "invite", display_name: "Ben Beispiel", email: "ben@example.invalid", tenant_name: "Musterverein Seeland", email_available: false }));
    await page.goto("/auth/set-password#token=e2e-token&kind=invite");
    await expect(page.getByRole("heading", { name: "Diese Adresse ist schon vergeben" })).toBeVisible();
    await expect(page.getByLabel("Neues Passwort")).toHaveCount(0);
  });
});

test("Personenseite: neue Login-Adresse wartet auf Bestätigung und lässt sich verwerfen", async ({ page }) => {
  test.setTimeout(90_000);
  const suffix = `${Date.now()}`;
  const email = `bestaetigen-${suffix}@example.invalid`;
  const created = await withTenantStepUp(page.request, process.env.E2E_USER_EMAIL ?? "admin@hocx.local", () => page.request.post("/api/users", {
    data: { display_name: `Bestätigung ${suffix}`, email, password: `Best-${randomBytes(12).toString("base64url")}-7q`, login_enabled: true },
  }));
  expect(created.status(), await created.text()).toBe(201);
  const person = await created.json();
  try {
    const real = await (await page.request.get(`/api/participants/${person.id}`)).json();
    const newEmail = `neu-${suffix}@example.invalid`;
    let pending: string | null = null;
    // Mailversand gilt als eingerichtet (sonst bliebe es im E2E-Stack beim direkten Weg)
    await page.route("**/api/auth/password-reset/available", (route) => json(route, 200, { enabled: true, disturbed: false }));
    await page.route(`**/api/participants/${person.id}/email-change`, (route) => {
      pending = null;
      return json(route, 200, { status: "cancelled" });
    });
    await page.route(`**/api/participants/${person.id}`, async (route) => {
      const method = route.request().method();
      if (method === "PATCH") {
        const body = route.request().postDataJSON() as { email?: string };
        if (body.email) pending = body.email;
        return json(route, 200, real);
      }
      if (method === "GET") {
        return json(route, 200, { ...real, pending_email: pending, pending_email_expires_at: pending ? new Date(Date.now() + 86_400_000).toISOString() : null });
      }
      return route.fallback();
    });

    await page.goto(`/participants/${person.id}`);
    await expect(page.getByRole("heading", { name: `Bestätigung ${suffix}`, exact: true })).toBeVisible({ timeout: 30_000 });
    // Personenseite 1.17: erst lesen, «Bearbeiten» öffnet die Karte «Stammdaten»
    const master = page.locator("#person-master");
    await master.getByRole("button", { name: "Bearbeiten", exact: true }).click();
    const field = master.getByLabel("E-Mail", { exact: true });
    await field.focus();
    await page.keyboard.press("ControlOrMeta+A");
    await page.keyboard.type(newEmail);
    await expect(page.getByText(/gilt erst, wenn die Person den Link/)).toBeVisible();
    await master.getByRole("button", { name: "Speichern", exact: true }).click();
    await expect(page.getByText(new RegExp(`Ausstehend: ${newEmail.replace(/[.]/g, "\\.")}`))).toBeVisible();
    // Bisherige Adresse bleibt stehen (gilt bis zur Bestätigung); die Karte ist wieder im Lesemodus
    await expect(master.getByRole("definition").filter({ hasText: email }).first()).toBeVisible();

    const discard = page.getByRole("button", { name: "Änderung verwerfen", exact: true });
    await discard.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText("Ausstehende Änderung der Login-Adresse verworfen")).toBeVisible();
    await expect(discard).toHaveCount(0);
  } finally {
    await page.unrouteAll({ behavior: "ignoreErrors" });
    await withTenantStepUp(page.request, process.env.E2E_USER_EMAIL ?? "admin@hocx.local", () => page.request.delete(`/api/users/${person.id}`));
  }
});
