import type { APIRequestContext, APIResponse } from "@playwright/test";
import fs from "node:fs/promises";
import { tenantTotpFile } from "./auth";
import { freshTotpCode, markTotpCounterUsed } from "./totp";

// Mandanten-Step-up (backend step_up_service.py): Ist die Anmeldung der Testsitzung älter als
// auth_step_up_admin_minutes (15 min), lehnt das Backend heikle Aktionen mit step_up_required ab.
// Im vollen Lauf hängt das von der Reihenfolge ab. Diese Hilfe führt die Anfrage aus und
// bestätigt bei step_up_required einmal per TOTP (Secret aus auth.setup.ts), dann erneut.
// Ein Code aus einem bereits verbrauchten 30-s-Fenster wird abgelehnt (Anti-Replay) und zählt als
// Fehlversuch; darum wartet die Hilfe auf ein unverbrauchtes Fenster (totp.ts freshTotpCode).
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
  const secrets = JSON.parse(await fs.readFile(tenantTotpFile, "utf-8")) as Record<string, string>;
  const secret = secrets[email];
  if (!secret) throw new Error(`Kein TOTP-Secret für ${email} in ${tenantTotpFile}`);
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
