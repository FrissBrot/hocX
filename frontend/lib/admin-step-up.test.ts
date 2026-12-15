import { beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
const assertion = vi.hoisted(() => vi.fn(async () => ({ id: "cred" })));
const unregisterSpy = vi.hoisted(() => vi.fn());
const setHandler = vi.hoisted(() => vi.fn(() => unregisterSpy));
vi.mock("@/lib/api/client", async (importOriginal) => ({
  detailCode: (await importOriginal<typeof import("@/lib/api/client")>()).detailCode,
  browserApiFetch: (path: string, init?: RequestInit) => api(path, init),
  setAdminStepUpHandler: setHandler,
}));
vi.mock("@/lib/webauthn", () => ({ getPasskeyAssertion: assertion }));

import { stepUpFetch } from "./admin-step-up";

beforeEach(() => vi.clearAllMocks());

it("bindet die Passkey-Bestätigung an Methode, Pfad und Body-Hash und sendet sie im Header", async () => {
  api.mockImplementation(async (path: string) =>
    path === "/api/admin/mfa/step-up/start" ? { flow_token: "flow-1", public_key: { challenge: "c" } } : { ok: true }
  );
  const body = JSON.stringify({ email: "a@b.example" });

  await stepUpFetch("admin-manage", "/api/admin/admins", { method: "post", body });

  const start = JSON.parse(api.mock.calls[0][1].body);
  const expectedHash = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(body))), (b) =>
    b.toString(16).padStart(2, "0")
  ).join("");
  expect(start).toEqual({ purpose: "admin-manage", method: "POST", path: "/api/admin/admins", body_sha256: expectedHash });
  expect(assertion).toHaveBeenCalledWith({ challenge: "c" });
  const [path, init] = api.mock.calls[1];
  expect(path).toBe("/api/admin/admins");
  expect(init.body).toBe(body);
  const header = init.headers["X-Hocx-Step-Up"] as string;
  const decoded = JSON.parse(atob(header.replace(/-/g, "+").replace(/_/g, "/")));
  expect(decoded).toEqual({ flow_token: "flow-1", credential: { id: "cred" } });
});

const ADMIN_STEP_UP = JSON.stringify({ detail: { code: "admin_step_up_required", purpose: "platform-settings", message: "x" } });

it("registerAdminStepUp: meldet adminStepUpRetryHeaders beim API-Client an und wieder ab", async () => {
  const { registerAdminStepUp, adminStepUpRetryHeaders } = await import("./admin-step-up");
  const unregister = registerAdminStepUp();
  expect(setHandler).toHaveBeenCalledWith(adminStepUpRetryHeaders);
  unregister();
  expect(unregisterSpy).toHaveBeenCalled();
});

it("adminStepUpRetryHeaders: Passkey für den Zweck aus der Antwort, gebunden an Methode, Pfad ohne Query und Body", async () => {
  const { adminStepUpRetryHeaders } = await import("./admin-step-up");
  api.mockImplementation(async () => ({ flow_token: "flow-2", public_key: { challenge: "d" } }));
  const body = JSON.stringify({ paused: true });
  const headers = await adminStepUpRetryHeaders("/api/admin/assistant?x=1", { method: "put", body, headers: { "X-Extra": "1" } }, ADMIN_STEP_UP);
  const start = JSON.parse(api.mock.calls[0][1].body);
  expect(start).toMatchObject({ purpose: "platform-settings", method: "PUT", path: "/api/admin/assistant" });
  expect(assertion).toHaveBeenCalledWith({ challenge: "d" });
  expect(headers?.["X-Hocx-Step-Up"]).toBeTruthy();
  expect(headers?.["X-Extra"]).toBe("1");
});

it("adminStepUpRetryHeaders: nicht zuständig ohne Zweck, ausserhalb /api/admin, bei FormData oder schon bestätigter Anfrage", async () => {
  const { adminStepUpRetryHeaders } = await import("./admin-step-up");
  expect(await adminStepUpRetryHeaders("/api/admin/x", { method: "PUT" }, JSON.stringify({ detail: { code: "admin_step_up_required" } }))).toBeNull();
  expect(await adminStepUpRetryHeaders("/api/admin/x", { method: "PUT" }, JSON.stringify({ detail: { code: "step_up_required", purpose: "x" } }))).toBeNull();
  expect(await adminStepUpRetryHeaders("/api/users/me", { method: "PATCH", body: "{}" }, ADMIN_STEP_UP)).toBeNull();
  expect(await adminStepUpRetryHeaders("/api/admin/tenants/import", { method: "POST", body: new FormData() }, ADMIN_STEP_UP)).toBeNull();
  expect(await adminStepUpRetryHeaders("/api/admin/admins", { method: "POST", body: "{}", headers: { "X-Hocx-Step-Up": "schon" } }, ADMIN_STEP_UP)).toBeNull();
  expect(api).not.toHaveBeenCalled();
});
