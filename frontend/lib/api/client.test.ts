import { afterEach, describe, expect, it, vi } from "vitest";

import {
  adminStepUpPurpose,
  ApiError,
  backendFetch,
  bindingFor,
  browserApiFetch,
  browserApiUpload,
  DEFAULT_BROWSER_TIMEOUT_MS,
  LONG_RUNNING_TIMEOUT_MS,
  safeReturnPath,
  SERVER_FETCH_TIMEOUT_MS,
  setAdminStepUpHandler,
  setStepUpHandler
} from "./client";

class FakeXhr {
  static last: FakeXhr;
  upload: { onprogress: ((event: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = { onprogress: null };
  status = 0;
  responseText = "";
  timeout = 0;
  withCredentials = false;
  method = "";
  url = "";
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  ontimeout: (() => void) | null = null;
  onabort: (() => void) | null = null;
  sent: unknown;
  constructor() {
    FakeXhr.last = this;
  }
  open(method: string, url: string) {
    this.method = method;
    this.url = url;
  }
  send(body: unknown) {
    this.sent = body;
  }
  abort() {
    this.onabort?.();
  }
  respond(status: number, text: string) {
    this.status = status;
    this.responseText = text;
    this.onload?.();
  }
}

describe("browserApiUpload", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reports upload progress and resolves the JSON response", async () => {
    vi.stubGlobal("XMLHttpRequest", FakeXhr);
    const onProgress = vi.fn();
    const body = new FormData();
    const promise = browserApiUpload<{ id: string }>("/api/upload", body, { timeoutMs: 1000, onProgress });

    const xhr = FakeXhr.last;
    expect(xhr.method).toBe("POST");
    expect(xhr.url).toBe("/api/upload");
    expect(xhr.withCredentials).toBe(true);
    expect(xhr.timeout).toBe(1000);
    expect(xhr.sent).toBe(body);

    xhr.upload.onprogress?.({ lengthComputable: true, loaded: 25, total: 100 });
    xhr.upload.onprogress?.({ lengthComputable: false, loaded: 50, total: 0 });
    expect(onProgress).toHaveBeenCalledTimes(1);
    expect(onProgress).toHaveBeenCalledWith(25, 100);

    xhr.respond(200, JSON.stringify({ id: "job-1" }));
    await expect(promise).resolves.toEqual({ id: "job-1" });
  });

  it("maps error responses like browserApiFetch", async () => {
    vi.stubGlobal("XMLHttpRequest", FakeXhr);
    const promise = browserApiUpload("/api/upload", new FormData(), { timeoutMs: 1000 });
    FakeXhr.last.respond(413, JSON.stringify({ detail: "Datei zu gross" }));
    const error = await promise.catch((err: unknown) => err);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ message: "Datei zu gross", kind: "validation", status: 413 });
  });

  it("rejects with a timeout error", async () => {
    vi.stubGlobal("XMLHttpRequest", FakeXhr);
    const promise = browserApiUpload("/api/upload", new FormData(), { timeoutMs: 1000 });
    FakeXhr.last.ontimeout?.();
    await expect(promise).rejects.toMatchObject({ kind: "timeout" });
  });
});

describe("Timeouts (Audit MAIN-FE-002/-004)", () => {
  afterEach(() => vi.restoreAllMocks());

  it("browserApiFetch nutzt den Standard oder den uebergebenen laengeren Timeout", async () => {
    const timeoutSpy = vi.spyOn(AbortSignal, "timeout");
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ ok: true }), { status: 200 }));

    await browserApiFetch("/api/a");
    expect(timeoutSpy).toHaveBeenLastCalledWith(DEFAULT_BROWSER_TIMEOUT_MS);

    await browserApiFetch("/api/b", { method: "POST", timeoutMs: LONG_RUNNING_TIMEOUT_MS });
    expect(timeoutSpy).toHaveBeenLastCalledWith(LONG_RUNNING_TIMEOUT_MS);
    // timeoutMs ist keine fetch-Option und darf nicht durchgereicht werden.
    const init = fetchSpy.mock.calls[1][1] as Record<string, unknown>;
    expect(init.timeoutMs).toBeUndefined();
    expect(init.method).toBe("POST");
  });

  it("backendFetch bricht ein haengendes Backend ab und wiederholt einen Timeout nicht", async () => {
    const timeoutSpy = vi.spyOn(AbortSignal, "timeout");
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockRejectedValue(new DOMException("timed out", "TimeoutError"));
    vi.spyOn(console, "error").mockImplementation(() => undefined);

    await expect(backendFetch("/api/auth/session")).resolves.toBeNull();
    expect(timeoutSpy).toHaveBeenCalledWith(SERVER_FETCH_TIMEOUT_MS);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it("backendFetch wiederholt einen echten Verbindungsfehler einmal", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch")
      .mockRejectedValueOnce(new TypeError("socket hang up"))
      .mockResolvedValueOnce(new Response(JSON.stringify({ authenticated: true }), { status: 200 }));

    await expect(backendFetch("/api/auth/session")).resolves.toEqual({ authenticated: true });
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });
});

describe("Überlast", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("schickt bei 503 overloaded auf die Überlast-Ansicht und merkt sich die Seite", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { pathname: "/protocols/1", search: "?x=1", assign });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ detail: "überlastet", code: "overloaded" }), { status: 503 }));

    await expect(browserApiFetch("/api/protocols")).rejects.toBeInstanceOf(ApiError);
    expect(assign).toHaveBeenCalledWith("/overload?from=%2Fprotocols%2F1%3Fx%3D1");
  });

  it("lässt db_busy und Admin-Aufrufe als normalen Fehler durch", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { pathname: "/", search: "", assign });
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ code: "db_busy" }), { status: 503 }));
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ code: "overloaded" }), { status: 503 }));

    await expect(browserApiFetch("/api/protocols")).rejects.toBeInstanceOf(ApiError);
    await expect(browserApiFetch("/api/admin/system-status")).rejects.toBeInstanceOf(ApiError);
    expect(assign).not.toHaveBeenCalled();
  });

  it("springt nur auf eigene relative Pfade zurück", () => {
    expect(safeReturnPath("/protocols?tab=open")).toBe("/protocols?tab=open");
    expect(safeReturnPath(null)).toBe("/");
    expect(safeReturnPath("https://evil.example")).toBe("/");
    expect(safeReturnPath("//evil.example")).toBe("/");
    expect(safeReturnPath("/\\evil.example")).toBe("/");
    expect(safeReturnPath("/overload?from=%2F")).toBe("/");
    // URL-Parser entfernt Tab/Zeilenumbruch: "/\t/evil.example" würde sonst zu "//evil.example".
    expect(safeReturnPath("/\t/evil.example")).toBe("/");
    expect(safeReturnPath("/\n/evil.example")).toBe("/");
    expect(safeReturnPath("/%5cevil.example")).toBe("/%5cevil.example");
  });
});

describe("403 der zentralen Prüfungen (require_permission/require_feature)", () => {
  afterEach(() => vi.restoreAllMocks());

  async function errorFor(detail: unknown) {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ detail }), { status: 403 }));
    return browserApiFetch("/api/x").catch((err: unknown) => err as ApiError);
  }

  it("zeigt statt «Permission required» bzw. «Feature 'x' …» eine übersetzte Meldung (über den Code)", async () => {
    const missing = await errorFor({ code: "permission_required", message: "Permission required" });
    expect(missing).toBeInstanceOf(ApiError);
    expect(missing.message).not.toBe("Permission required");
    expect(missing.message).toMatch(/Berechtigung/);
    expect(missing.kind).toBe("auth");

    const unbooked = await errorFor({ code: "feature_not_booked", message: "Feature 'custom_domain' nicht gebucht", params: { feature: "custom_domain" } });
    expect(unbooked.message).not.toContain("custom_domain");
    expect(unbooked.message).toMatch(/Abo/);
    // Der Code bleibt für Bereichsübersetzungen lesbar
    expect((unbooked.detail as { code: string }).code).toBe("feature_not_booked");

    const readOnly = await errorFor({ code: "feature_read_only", message: "Feature 'finance' nur noch lesend (nicht mehr im Abo)" });
    expect(readOnly.message).not.toContain("'finance'");
    expect(readOnly.message).toMatch(/nur noch lesend/i);
  });

  it("lässt andere 403-Meldungen und unbekannte Codes unverändert", async () => {
    const other = await errorFor("Tenant not accessible");
    expect(other.message).toBe("Tenant not accessible");
    const unknown = await errorFor({ code: "constructor", message: "Andere Prüfung" });
    expect(unknown.message).toBe("Andere Prüfung");
  });
});

describe("403 step_up_required (Bugfix 1.12: Erweitern nie still verlieren)", () => {
  afterEach(() => vi.restoreAllMocks());
  const STEP_UP = { detail: { code: "step_up_required", message: "Bitte bestätige zuerst deine Identität", max_age_minutes: 10 } };

  function serverAnswers(...bodies: [number, unknown][]) {
    const spy = vi.spyOn(globalThis, "fetch");
    for (const [status, body] of bodies) spy.mockImplementationOnce(async () => new Response(JSON.stringify(body), { status }));
    return spy;
  }

  it("ohne registrierten Dialog: Fehler mit Code, damit der Aufrufer «nicht gespeichert» zeigen kann", async () => {
    serverAnswers([403, STEP_UP]);
    const error = (await browserApiFetch("/api/x", { method: "PATCH" }).catch((err: unknown) => err)) as ApiError;
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(403);
    expect((error.detail as { code: string }).code).toBe("step_up_required");
  });

  it("abgebrochener Dialog: kein zweiter Versuch, derselbe Fehler", async () => {
    const handler = vi.fn(async () => false);
    const unregister = setStepUpHandler(handler);
    const spy = serverAnswers([403, STEP_UP]);
    const error = (await browserApiFetch("/api/x", { method: "PATCH", stepUpDescription: "Warum" }).catch((err: unknown) => err)) as ApiError;
    unregister();
    expect(handler).toHaveBeenCalledWith("Warum", undefined);
    expect(spy).toHaveBeenCalledTimes(1);
    expect((error.detail as { code: string }).code).toBe("step_up_required");
  });

  it("reicht den Grund des Backends an den Dialog weiter (Sitzung aus anderem Land/Netz)", async () => {
    const handler = vi.fn(async () => false);
    const unregister = setStepUpHandler(handler);
    serverAnswers([403, { detail: { code: "step_up_required", reason: "location_changed", max_age_minutes: 0 } }]);
    await browserApiFetch("/api/x").catch(() => undefined);
    unregister();
    expect(handler).toHaveBeenCalledWith(undefined, "location_changed");
  });

  it("bestätigt: genau ein zweiter Versuch, dessen Antwort zählt", async () => {
    const unregister = setStepUpHandler(async () => true);
    const spy = serverAnswers([403, STEP_UP], [200, { id: "c1", saved: true }]);
    const result = await browserApiFetch<{ saved: boolean }>("/api/x", { method: "PATCH" });
    unregister();
    expect(result.saved).toBe(true);
    expect(spy).toHaveBeenCalledTimes(2);
  });
});

describe("403 action_confirmation_required (1.13: Bestätigung genau dieser Anfrage)", () => {
  afterEach(() => vi.restoreAllMocks());
  const CONFIRM = { detail: { code: "action_confirmation_required", message: "Bitte bestätige diese Aktion", action: "user.email_change" } };

  function serverAnswers(...bodies: [number, unknown][]) {
    const spy = vi.spyOn(globalThis, "fetch");
    for (const [status, body] of bodies) spy.mockImplementationOnce(async () => new Response(JSON.stringify(body), { status }));
    return spy;
  }

  it("bindet Methode, Pfad ohne Query und SHA-256 des Bodys", async () => {
    const binding = await bindingFor("post", "/api/users/me/email-change?x=1", '{"email":"a@b.ch"}');
    expect(binding).toEqual({
      method: "POST",
      path: "/api/users/me/email-change",
      // sha256('{"email":"a@b.ch"}')
      body_sha256: expect.stringMatching(/^[0-9a-f]{64}$/),
    });
    const empty = await bindingFor("POST", "/api/users/me/mfa/totp/start", undefined);
    expect(empty?.body_sha256).toBe("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
    expect(await bindingFor("POST", "/api/x", new FormData())).toBeNull();
  });

  it("wiederholt genau einmal mit dem Einmal-Token im Header", async () => {
    const handler = vi.fn(async () => "einmal-token");
    const unregister = setStepUpHandler(handler);
    const spy = serverAnswers([403, CONFIRM], [200, { ok: true }]);
    const body = JSON.stringify({ email: "neu@example.com" });
    const result = await browserApiFetch<{ ok: boolean }>("/api/users/me/email-change", { method: "POST", body });
    unregister();
    expect(result.ok).toBe(true);
    expect(handler).toHaveBeenCalledWith(undefined, "action", expect.objectContaining({ method: "POST", path: "/api/users/me/email-change" }));
    const retry = spy.mock.calls[1][1] as RequestInit;
    expect((retry.headers as Record<string, string>)["X-Hocx-Confirm"]).toBe("einmal-token");
    expect(retry.body).toBe(body);
  });

  it("abgebrochen: kein zweiter Versuch, Fehler mit Code", async () => {
    const unregister = setStepUpHandler(async () => false);
    const spy = serverAnswers([403, CONFIRM]);
    const error = (await browserApiFetch("/api/users/me/mfa/totp/start", { method: "POST" }).catch((err: unknown) => err)) as ApiError;
    unregister();
    expect(spy).toHaveBeenCalledTimes(1);
    expect((error.detail as { code: string }).code).toBe("action_confirmation_required");
  });

  it("Sperrfrist nach Reset: zentrale, übersetzte Meldung statt Backend-Text", async () => {
    serverAnswers([403, { detail: { code: "reset_cooldown", message: "roh", until: "2026-12-06T10:00:00Z" } }]);
    const error = (await browserApiFetch("/api/roles", { method: "POST", body: "{}" }).catch((err: unknown) => err)) as ApiError;
    expect(error.message).not.toBe("roh");
  });
});

describe("403 admin_step_up_required (1.17: Passkey-Abfrage zentral im Admin-Panel)", () => {
  afterEach(() => vi.restoreAllMocks());
  const ADMIN_STEP_UP = { detail: { code: "admin_step_up_required", purpose: "platform-settings", message: "Diese Aktion muss mit einem Passkey bestätigt werden" } };

  function serverAnswers(...bodies: [number, unknown][]) {
    const spy = vi.spyOn(globalThis, "fetch");
    for (const [status, body] of bodies) spy.mockImplementationOnce(async () => new Response(JSON.stringify(body), { status }));
    return spy;
  }

  it("fragt den Passkey für Zweck, Methode, Pfad und Body ab und wiederholt genau einmal mit dem Header", async () => {
    const handler = vi.fn(async () => ({ "X-Hocx-Step-Up": "bestaetigt" }));
    const unregister = setAdminStepUpHandler(handler);
    const spy = serverAnswers([403, ADMIN_STEP_UP], [200, { saved: true }]);
    const body = JSON.stringify({ models: { answer: "m" } });
    const result = await browserApiFetch<{ saved: boolean }>("/api/admin/assistant?x=1", { method: "PUT", body });
    unregister();
    expect(result.saved).toBe(true);
    expect(handler).toHaveBeenCalledWith("platform-settings", "PUT", "/api/admin/assistant", body);
    expect(spy).toHaveBeenCalledTimes(2);
    const retry = spy.mock.calls[1][1] as RequestInit;
    expect((retry.headers as Record<string, string>)["X-Hocx-Step-Up"]).toBe("bestaetigt");
    expect(retry.body).toBe(body);
  });

  it("Bestätigung erneut abgelehnt: kein dritter Versuch, Fehler mit Code", async () => {
    const handler = vi.fn(async () => ({ "X-Hocx-Step-Up": "abgelaufen" }));
    const unregister = setAdminStepUpHandler(handler);
    const spy = serverAnswers([403, ADMIN_STEP_UP], [403, ADMIN_STEP_UP]);
    const error = (await browserApiFetch("/api/admin/assistant/cost-cap", { method: "PUT", body: "{}" }).catch((err: unknown) => err)) as ApiError;
    unregister();
    expect(handler).toHaveBeenCalledTimes(1);
    expect(spy).toHaveBeenCalledTimes(2);
    expect((error.detail as { code: string }).code).toBe("admin_step_up_required");
  });

  it("Passkey-Abfrage abgebrochen: Fehler, kein zweiter Versuch", async () => {
    const unregister = setAdminStepUpHandler(async () => {
      throw new DOMException("abgebrochen", "NotAllowedError");
    });
    const spy = serverAnswers([403, ADMIN_STEP_UP]);
    await expect(browserApiFetch("/api/admin/assistant", { method: "PUT", body: "{}" })).rejects.toThrow();
    unregister();
    expect(spy).toHaveBeenCalledTimes(1);
  });

  it("schon bestätigte Anfrage (stepUpFetch), FormData oder Pfad ausserhalb /api/admin: nicht erneut fragen", async () => {
    const handler = vi.fn(async () => ({ "X-Hocx-Step-Up": "x" }));
    const unregister = setAdminStepUpHandler(handler);
    serverAnswers([403, ADMIN_STEP_UP], [403, ADMIN_STEP_UP], [403, ADMIN_STEP_UP]);
    await browserApiFetch("/api/admin/admins", { method: "POST", body: "{}", headers: { "X-Hocx-Step-Up": "schon" } }).catch(() => undefined);
    await browserApiFetch("/api/admin/tenants/import", { method: "POST", body: new FormData() }).catch(() => undefined);
    await browserApiFetch("/api/users/me", { method: "PATCH", body: "{}" }).catch(() => undefined);
    unregister();
    expect(handler).not.toHaveBeenCalled();
  });

  it("ohne Zweck in der Antwort (ältere Backends) oder ohne Admin-Shell: Fehler wie bisher", async () => {
    serverAnswers([403, { detail: { code: "admin_step_up_required", message: "x" } }]);
    const error = (await browserApiFetch("/api/admin/assistant", { method: "PUT", body: "{}" }).catch((err: unknown) => err)) as ApiError;
    expect(error.status).toBe(403);
    expect(adminStepUpPurpose(JSON.stringify(ADMIN_STEP_UP))).toBe("platform-settings");
    expect(adminStepUpPurpose(JSON.stringify({ detail: { code: "step_up_required", purpose: "x" } }))).toBeNull();
  });
});
