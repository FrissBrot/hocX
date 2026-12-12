import { expect, request } from "@playwright/test";
import { setUpTenantPasskey, verifyTenantPasskey } from "./tenant-passkey";
import { currentTotpCode, markTotpCounterUsed, registerTotpSecret, totpCounter, waitForNextTotpWindow } from "./totp";

// Any user with an admin role in any tenant must have MFA before being considered
// authenticated (mfa_service.py's user_requires_mfa). The seeded demo accounts start
// with zero factors, so an admin's first login comes back "setup_required"; a later
// login for the *same* already-enrolled account (this file logs admin@hocx.local in
// once for authFiles.admin) instead comes back
// "verification_required" - remember each email's TOTP secret (and which 30s counter
// it was last used for, so a later verify can wait out anti-replay) across calls.
export const totpFactors = new Map<string, { secret: string; lastCounter: number }>();

export async function authenticate(email: string, file: string, password = process.env.E2E_USER_PASSWORD ?? "ChangeMe123!") {
  // Origin wie im Browser: daraus leitet das Backend Origin und RP-ID der Passkey-Zeremonie ab (1.15)
  const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
  const context = await request.newContext({ baseURL, extraHTTPHeaders: { Origin: new URL(baseURL).origin } });
  const response = await context.post("/api/auth/login", { data: { email, password } });
  expect(response.ok(), await response.text()).toBeTruthy();
  const body = await response.json();

  if (body.mfa?.status === "setup_required" && body.mfa.passkey_required && body.mfa.can_add_totp === false) {
    // Passkey-Pflicht für Admins (1.15): Einrichtung nur mit Passkey (tenant-passkey.ts)
    await setUpTenantPasskey(context, email, body.mfa.ticket);
  } else if (
    body.mfa?.status === "verification_required"
    && (body.mfa.available_methods ?? []).every((method: { factor_type: string }) => method.factor_type === "webauthn")
  ) {
    await verifyTenantPasskey(context, email, body.mfa.ticket);
  } else if (body.mfa?.status === "setup_required") {
    // Complete TOTP enrolment through the same ticket-based flow the real login page uses.
    const start = await context.post("/api/auth/mfa/totp/setup/start", { data: { ticket: body.mfa.ticket } });
    expect(start.ok(), await start.text()).toBeTruthy();
    const { flow_token, secret } = await start.json();
    const now = Date.now();
    const complete = await context.post("/api/auth/mfa/totp/setup/complete", {
      data: { flow_token, code: currentTotpCode(secret, now) },
    });
    expect(complete.ok(), await complete.text()).toBeTruthy();
    totpFactors.set(email, { secret, lastCounter: totpCounter(now) });
    registerTotpSecret(email, secret);
    await markTotpCounterUsed(secret, totpCounter(now));
  } else if (body.mfa?.status === "verification_required") {
    const factor = totpFactors.get(email);
    if (!factor) throw new Error(`No remembered TOTP secret for ${email} to answer "verification_required"`);
    await waitForNextTotpWindow(factor.lastCounter);
    const now = Date.now();
    const verify = await context.post("/api/auth/mfa/totp/verify", {
      data: { ticket: body.mfa.ticket, code: currentTotpCode(factor.secret, now) },
    });
    expect(verify.ok(), await verify.text()).toBeTruthy();
    factor.lastCounter = totpCounter(now);
    await markTotpCounterUsed(factor.secret, factor.lastCounter);
    // Passkey-Pflicht (1.15): nach dem bisherigen Faktor folgt die Passkey-Einrichtung
    const verified = await verify.json();
    if (verified.mfa?.status === "setup_required") await setUpTenantPasskey(context, email, verified.mfa.ticket);
  } else if (body.mfa) {
    throw new Error(`Unexpected MFA state for ${email}: ${body.mfa.status}`);
  }

  await context.storageState({ path: file });
  return context;
}

