import { request, type APIResponse, type Route } from "@playwright/test";

import { authFiles, platformApproverSpecPasskeyFile, type PlatformApproverSpecPasskey } from "./auth";
import { SoftPasskey, stepUpHeaders } from "./soft-passkey";

// Vier-Augen (1.20, RBAC Phase 1 RB3, backend services/admin_approval_service.py): eine Aktion der
// Vier-Augen-Liste antwortet nach der Passkey-Bestätigung mit 409 admin_approval_required. Der zweite
// Owner (authFiles.platformApprover, angelegt von scripts/e2e.sh) gibt frei, danach wird dieselbe
// Anfrage mit frischer Bestätigung wiederholt - genau wie im Betrieb.

const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000";
const origin = new URL(baseURL).origin;

type Headers = Record<string, string>;

export function approvalOf(text: string): { id: string; code: string } | null {
  try {
    const detail = JSON.parse(text)?.detail;
    return detail?.code === "admin_approval_required" && typeof detail.approval?.id === "string" ? detail.approval : null;
  } catch {
    return null;
  }
}

/** Antrag als zweiter Owner freigeben (mit dessen Software-Passkey dieser Spec). */
export async function approveAsSecondOwner(spec: PlatformApproverSpecPasskey, approvalId: string): Promise<void> {
  const file = platformApproverSpecPasskeyFile(spec);
  const passkey = await SoftPasskey.load(file);
  if (!passkey) throw new Error(`${file} fehlt (auth.setup.ts)`);
  const context = await request.newContext({ baseURL, storageState: authFiles.platformApprover, extraHTTPHeaders: { Origin: origin } });
  try {
    const path = `/api/admin/approvals/${approvalId}/approve`;
    const body = "{}";
    const headers = await stepUpHeaders(context, passkey, origin, "approval-decide", "POST", path, body);
    await passkey.save(file);
    const response = await context.post(path, { data: body, headers: { "Content-Type": "application/json", ...headers } });
    if (!response.ok()) throw new Error(`Freigabe ${approvalId}: ${response.status()} ${await response.text()}`);
  } finally {
    await context.dispose();
  }
}

/** API-Aufruf einer Vier-Augen-Aktion: Antrag -> Freigabe durch den zweiten Owner -> erneut mit frischer Bestätigung. */
export async function withFourEyes(
  spec: PlatformApproverSpecPasskey, send: (headers: Headers) => Promise<APIResponse>, confirm: () => Promise<Headers>,
): Promise<APIResponse> {
  const first = await send(await confirm());
  if (first.status() !== 409) return first;
  const approval = approvalOf(await first.text());
  if (!approval) return first;
  await approveAsSecondOwner(spec, approval.id);
  return send(await confirm());
}

/** Browser-Anfrage (page.route) einer Vier-Augen-Aktion: die Antwort holt der Test selbst, gibt bei
 * 409 frei, wiederholt und reicht die endgültige Antwort an die Seite weiter. */
export async function routeWithFourEyes(route: Route, spec: PlatformApproverSpecPasskey, confirm: () => Promise<Headers>): Promise<void> {
  const base = Object.fromEntries(Object.entries(route.request().headers()).filter(([name]) => name.toLowerCase() !== "x-hocx-step-up"));
  const once = async () => route.fetch({ headers: { ...base, ...(await confirm()) } });
  let response = await once();
  if (response.status() === 409) {
    const approval = approvalOf(await response.text());
    if (approval) {
      await approveAsSecondOwner(spec, approval.id);
      response = await once();
    }
  }
  await route.fulfill({ response });
}
