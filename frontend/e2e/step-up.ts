import { expect, type APIRequestContext, type APIResponse, type Page } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs/promises";
import { tenantTotpFile } from "./auth";
import { answerPasskeyInPage, tenantPasskey, tenantPasskeyStepUp } from "./tenant-passkey";
import { freshTotpCode, markTotpCounterUsed, registeredTotpSecret } from "./totp";

// Mandanten-Step-up (backend step_up_service.py): Ist die Anmeldung der Testsitzung älter als
// auth_step_up_admin_minutes (15 min), lehnt das Backend heikle Aktionen mit step_up_required ab.
// Im vollen Lauf hängt das von der Reihenfolge ab. Diese Hilfe führt die Anfrage aus und
// bestätigt bei step_up_required einmal per TOTP (Secret aus auth.setup.ts), dann erneut.
// Ein Code aus einem bereits verbrauchten 30-s-Fenster wird abgelehnt (Anti-Replay) und zählt als
// Fehlversuch; darum wartet die Hilfe auf ein unverbrauchtes Fenster (totp.ts freshTotpCode).
// Secret des Kontos: zuerst aus dem Fixture isolated-tenant.ts (im selben Prozess angelegt), sonst aus
// der Datei von auth.setup.ts.
async function totpSecretFor(email: string): Promise<string> {
  const registered = registeredTotpSecret(email);
  if (registered) return registered;
  const secrets = JSON.parse(await fs.readFile(tenantTotpFile, "utf-8")) as Record<string, string>;
  const secret = secrets[email];
  if (!secret) throw new Error(`Kein TOTP-Secret für ${email} in ${tenantTotpFile}`);
  return secret;
}

export async function withTenantStepUp(
  context: APIRequestContext,
  email: string,
  call: () => Promise<APIResponse>,
): Promise<APIResponse> {
  const first = await call();
  if (first.ok() || !(await first.text()).includes("step_up_required")) return first;
  await confirmTenantStepUp(context, email);
  return call();
}

// Bestätigt die Sitzung vorab per TOTP, etwa vor einem Dialog, der sonst «Identität bestätigen»
// zeigen würde. Für den Browser page.request übergeben (teilt die Cookies der Seite).
export async function confirmTenantStepUp(context: APIRequestContext, email: string): Promise<void> {
  // Passkey-Pflicht (1.15): Admins bestätigen nur mit Passkey
  if (await tenantPasskey(email)) {
    await tenantPasskeyStepUp(context, email);
    return;
  }
  const secret = await totpSecretFor(email);
  let lastError = "";
  // Nur Codes aus noch unverbrauchten Fenstern (freshTotpCode): ein zweiter Versuch ist nur nötig,
  // wenn ein anderer Prozess dasselbe Fenster gleichzeitig verbraucht hat.
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const { code, counter } = await freshTotpCode(secret);
    const confirm = await context.post("/api/auth/step-up", { data: { method: "totp", code } });
    await markTotpCounterUsed(secret, counter);
    if (confirm.ok()) return;
    lastError = await confirm.text();
    if (lastError.includes("mfa_locked")) break;
  }
  throw new Error(`Step-up per TOTP für ${email} fehlgeschlagen: ${lastError}`);
}


async function tenantSecret(email: string): Promise<string> {
  const secret = await totpSecretFor(email);
  return secret;
}

// Faktor-Bestätigung im Vorgang (1.13, backend auth_security/action_confirm.py): Persistenz-Aktionen
// (Faktor, Login-Adresse, Organisations-Export, Claude-Verbindung, Passwort) brauchen IMMER eine
// Bestätigung genau dieser Anfrage - ein junges Step-up-Fenster genügt nicht. Diese Hilfe bestätigt
// per TOTP mit Bindung (Methode, Pfad, SHA-256 des Bodys) und schickt die Anfrage mit dem Einmal-Token.
export async function confirmedRequest(
  context: APIRequestContext,
  email: string,
  method: "POST" | "PUT" | "PATCH" | "DELETE",
  path: string,
  options: { data?: unknown; headers?: Record<string, string> } = {},
): Promise<APIResponse> {
  const body = options.data === undefined ? "" : JSON.stringify(options.data);
  const binding = { method, path: path.split("?")[0], body_sha256: crypto.createHash("sha256").update(body).digest("hex") };
  let token = "";
  let lastError = "";
  if (await tenantPasskey(email)) {
    token = (await tenantPasskeyStepUp(context, email, binding, options.headers)) ?? "";
  }
  const secret = token ? "" : await tenantSecret(email);
  for (let attempt = 0; attempt < 3 && !token; attempt += 1) {
    const { code, counter } = await freshTotpCode(secret);
    const confirm = await context.post("/api/auth/step-up", { data: { method: "totp", code, binding }, headers: options.headers });
    await markTotpCounterUsed(secret, counter);
    if (confirm.ok()) token = ((await confirm.json()) as { confirmation: string }).confirmation;
    else lastError = await confirm.text();
  }
  if (!token) throw new Error(`Bestätigung im Vorgang für ${email} fehlgeschlagen: ${lastError}`);
  return context.fetch(path, {
    method,
    headers: { ...(options.headers ?? {}), "Content-Type": "application/json", "X-Hocx-Confirm": token },
    data: body || undefined,
  });
}

// Im Browser: der Dialog «Identität bestätigen» ist offen (Aktion verlangt die Bestätigung im
// Vorgang). Code aus einem unverbrauchten Fenster per Tastatur eingeben und mit Enter bestätigen.
export async function confirmStepUpDialog(page: Page, email: string): Promise<void> {
  const dialog = page.getByRole("dialog", { name: "Identität bestätigen" });
  await expect(dialog).toBeVisible();
  if (await tenantPasskey(email)) {
    // Passkey-Pflicht (1.15): der Dialog bietet nur den Passkey - Abfrage mit dem Software-Passkey beantworten
    await answerPasskeyInPage(page, email);
    const confirmed = page.waitForResponse((response) => response.url().endsWith("/api/auth/step-up") && response.request().method() === "POST");
    await dialog.getByRole("button", { name: "Bestätigen" }).click();
    const response = await confirmed;
    if (!response.ok()) throw new Error(`Bestätigung im Dialog per Passkey fehlgeschlagen: ${await response.text()}`);
    await expect(dialog).toHaveCount(0);
    return;
  }
  const secret = await tenantSecret(email);
  const field = dialog.getByRole("textbox", { name: /Code aus der Authenticator-App/ });
  await expect(field).toBeFocused();
  // Parallele Specs nutzen dasselbe Admin-Secret: hat ein anderer Worker das Fenster gerade verbraucht
  // (Anti-Replay, totp_invalid), mit dem nächsten unverbrauchten Fenster wiederholen (höchstens viermal).
  let lastText = "";
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const { code, counter } = await freshTotpCode(secret);
    await field.fill("");
    await field.focus();
    await page.keyboard.type(code);
    const confirmed = page.waitForResponse((response) => response.url().endsWith("/api/auth/step-up") && response.request().method() === "POST");
    await page.keyboard.press("Enter");
    const response = await confirmed;
    await markTotpCounterUsed(secret, counter);
    if (response.ok()) {
      await expect(dialog).toHaveCount(0);
      return;
    }
    lastText = await response.text();
    if (!lastText.includes("totp_invalid")) break;
  }
  throw new Error(`Bestätigung im Dialog fehlgeschlagen: ${lastText}`);
}
