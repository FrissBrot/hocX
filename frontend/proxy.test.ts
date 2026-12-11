import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

// Eigene Origin des Google Pickers (proxy.ts liest die Variable beim Laden des Moduls)
vi.hoisted(() => {
  process.env.CLOUD_IMPORT_PICKER_DOMAIN = "picker.example.ch";
  // Zustimmungsseite «Claude verbinden»: Formular-POST an den Connector, der an Claude weiterleitet
  process.env.CLAUDE_CONNECTOR_DOMAIN = "connect.example.ch";
  process.env.CLAUDE_ALLOWED_REDIRECT_URIS = "https://claude.ai/api/mcp/auth_callback, http://insecure.example/cb, https://*.evil.example/x";
});

import { proxy } from "./proxy";

function unauthenticatedBackend() {
  return vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ authenticated: false }), { status: 200 }));
}

describe("proxy", () => {
  afterEach(() => vi.restoreAllMocks());

  it("leitet nicht eingeloggte Besucher der App auf /login um", async () => {
    unauthenticatedBackend();

    const response = await proxy(new NextRequest("https://app.example.ch/photos"));

    expect(response.headers.get("location")).toBe("https://app.example.ch/login");
  });

  it("fragt die Sitzung mit Probe-Header ab, damit das Backend keinen Domain-Wechsel-Link erzeugt (F-193)", async () => {
    const fetchSpy = unauthenticatedBackend();

    await proxy(new NextRequest("https://app.example.ch/photos", { headers: { cookie: "hocx_session=x" } }));

    const init = fetchSpy.mock.calls[0]?.[1] as RequestInit | undefined;
    const headers = (init?.headers ?? {}) as Record<string, string>;
    expect(headers["X-Hocx-Session-Probe"]).toBe("1");
    expect(headers.Cookie).toBe("hocx_session=x");
  });

  it("leitet nach beendeter Gerätebindung (DBSC) mit Hinweis auf /login, ohne die Anmeldeseite selbst zu prüfen", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ authenticated: false, ended_reason: "device_binding_required" }), { status: 200 })
    );

    const response = await proxy(new NextRequest("https://app.example.ch/photos"));
    expect(response.headers.get("location")).toBe("https://app.example.ch/login?reason=device_binding_required");

    // Keine Weiterleitungsschleife: /login wird ohne Sitzungsprüfung ausgeliefert
    fetchSpy.mockClear();
    const login = await proxy(new NextRequest("https://app.example.ch/login?reason=device_binding_required"));
    expect(login.headers.get("location")).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("leitet bei Überlast neue Nutzer auf /overload mit Rücksprungziel um", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ code: "overloaded" }), { status: 503 }));

    const response = await proxy(new NextRequest("https://app.example.ch/protocols?tab=open"));

    expect(response.headers.get("location")).toBe("https://app.example.ch/overload?from=%2Fprotocols%3Ftab%3Dopen");
  });

  it("zeigt die Überlast-Ansicht ohne Sitzungsprüfung", async () => {
    const fetchSpy = unauthenticatedBackend();

    const response = await proxy(new NextRequest("https://app.example.ch/overload?from=%2Fphotos"));

    expect(response.headers.get("location")).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("behandelt andere 503-Antworten nicht als Überlast", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ code: "db_busy" }), { status: 503 }));

    const response = await proxy(new NextRequest("https://app.example.ch/photos"));

    expect(response.headers.get("location")).toBeNull();
  });

  it("lässt öffentliche Freigabe-Links ohne Login durch", async () => {
    const fetchSpy = unauthenticatedBackend();

    const response = await proxy(new NextRequest("https://app.example.ch/share/abc123"));

    expect(response.headers.get("location")).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("setzt pro Request eine Nonce-CSP ohne unsafe-inline für Skripte (MAIN-FE-013)", async () => {
    unauthenticatedBackend();

    const first = await proxy(new NextRequest("https://app.example.ch/share/abc"));
    const second = await proxy(new NextRequest("https://app.example.ch/share/abc"));

    const csp = first.headers.get("content-security-policy") ?? "";
    const scriptSrc = csp.split("; ").find((directive) => directive.startsWith("script-src")) ?? "";
    expect(scriptSrc).toMatch(/'nonce-[A-Za-z0-9+/=]{20,}'/);
    expect(scriptSrc).toContain("'strict-dynamic'");
    expect(scriptSrc).not.toContain("'unsafe-inline'");
    expect(second.headers.get("content-security-policy")).not.toBe(csp);
    // Next und layout.tsx bekommen dieselbe Nonce über die Request-Header.
    const nonce = scriptSrc.match(/'nonce-([^']+)'/)?.[1];
    expect(first.headers.get("x-middleware-request-x-nonce")).toBe(nonce);
  });

  it("lockert die CSP nur auf der Picker-Origin und nur für die Picker-Seite (Security-Review 1.6)", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ authenticated: true }), { status: 200 }));
    const directive = (csp: string, name: string) => csp.split("; ").find((entry) => entry.startsWith(`${name} `)) ?? "";
    const onHost = (host: string, path: string) => proxy(new NextRequest(`https://${host}${path}`, { headers: { host } }));

    const response = await onHost("picker.example.ch", "/google-picker");
    const picker = response.headers.get("content-security-policy") ?? "";
    expect(response.status).toBe(200);
    expect(directive(picker, "frame-src")).toBe("frame-src https://docs.google.com https://drive.google.com");
    expect(directive(picker, "script-src")).toContain("https://apis.google.com");
    expect(directive(picker, "script-src")).toMatch(/'nonce-[^']+'/);
    expect(directive(picker, "script-src")).not.toContain("'unsafe-inline'");
    expect(directive(picker, "frame-ancestors")).toBe("frame-ancestors 'none'");
    // Ohne Sitzungsprüfung (auf dieser Origin gibt es keine Sitzung)
    expect(fetchSpy).not.toHaveBeenCalled();

    // Auf der Picker-Origin nichts anderes
    for (const path of ["/", "/files/import", "/google-picker/x", "/login", "/admin"]) {
      expect((await onHost("picker.example.ch", path)).status, path).toBe(404);
    }
    // Auf der App-Origin gibt es die Picker-Seite nicht, und nirgends eine gelockerte CSP
    for (const path of ["/google-picker", "/google-picker/x", "/files/import/google-picker", "/files/import", "/photos", "/share/abc"]) {
      const appResponse = await onHost("app.example.ch", path);
      const csp = appResponse.headers.get("content-security-policy") ?? "";
      if (path.startsWith("/google-picker")) expect(appResponse.status, path).toBe(404);
      expect(directive(csp, "frame-src"), path).toBe("frame-src 'none'");
      expect(csp, path).not.toContain("google");
    }
  });

  it("erlaubt den Formular-POST an den Connector nur auf /claude-connect (Vertrag Abschnitt 3)", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ authenticated: true }), { status: 200 }));
    const directive = (csp: string, name: string) => csp.split("; ").find((entry) => entry.startsWith(`${name} `)) ?? "";
    const onHost = (host: string, path: string) => proxy(new NextRequest(`https://${host}${path}`, { headers: { host } }));

    const consent = (await onHost("app.example.ch", "/claude-connect")).headers.get("content-security-policy") ?? "";
    // Connector-Host und die https-Origin der Redirect-URI (303 nach dem POST); http und Wildcards fallen weg
    expect(directive(consent, "form-action")).toBe("form-action 'self' https://connect.example.ch https://claude.ai");
    expect(consent).not.toContain("insecure.example");
    expect(consent).not.toContain("*");
    expect(directive(consent, "script-src")).not.toContain("'unsafe-inline'");
    expect(directive(consent, "frame-ancestors")).toBe("frame-ancestors 'none'");
    expect(directive(consent, "connect-src")).toBe("connect-src 'self'");

    // Alle anderen Seiten (und /claude-connect auf fremden Origins) behalten form-action 'self'
    const others: Array<[string, string]> = [
      ["app.example.ch", "/"],
      ["app.example.ch", "/login"],
      ["app.example.ch", "/profile/connections"],
      ["app.example.ch", "/claude-connect/x"],
      ["picker.example.ch", "/google-picker"],
    ];
    for (const [host, path] of others) {
      const csp = (await onHost(host, path)).headers.get("content-security-policy") ?? "";
      expect(directive(csp, "form-action"), `${host}${path}`).toBe("form-action 'self'");
      expect(csp, `${host}${path}`).not.toContain("connect.example.ch");
    }
  });

  it("setzt die CSP auch auf Weiterleitungen", async () => {
    unauthenticatedBackend();

    const response = await proxy(new NextRequest("https://app.example.ch/photos"));

    expect(response.headers.get("location")).toBe("https://app.example.ch/login");
    expect(response.headers.get("content-security-policy")).toContain("'strict-dynamic'");
  });

  it("lässt die Bestätigung des Domain-Wechsels ohne Login durch", async () => {
    const fetchSpy = unauthenticatedBackend();

    const response = await proxy(new NextRequest("https://kunde.example.org/auth/bridge?token=abc"));

    expect(response.headers.get("location")).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("schreibt die Website-Domain ohne Login auf /website um", async () => {
    vi.stubEnv("TRAEFIK_WEBSITE_DOMAIN", "www.example.ch");
    vi.resetModules();
    const { proxy: websiteProxy } = await import("./proxy");
    const fetchSpy = unauthenticatedBackend();

    const response = await websiteProxy(new NextRequest("http://0.0.0.0:3000/", { headers: { host: "www.example.ch" } }));

    expect(response.headers.get("location")).toBeNull();
    expect(response.headers.get("x-middleware-rewrite")).toBe("http://0.0.0.0:3000/website");
    expect(fetchSpy).not.toHaveBeenCalled();
    vi.unstubAllEnvs();
  });

  it("liefert Datenschutzerklärung und Nutzungsbedingungen auf der Website-Domain ohne Login aus", async () => {
    vi.stubEnv("TRAEFIK_WEBSITE_DOMAIN", "www.example.ch");
    vi.resetModules();
    const { proxy: websiteProxy } = await import("./proxy");
    const fetchSpy = unauthenticatedBackend();

    for (const page of ["privacy", "terms"]) {
      const response = await websiteProxy(new NextRequest(`http://0.0.0.0:3000/${page}`, { headers: { host: "www.example.ch" } }));
      expect(response.headers.get("location")).toBeNull();
      expect(response.headers.get("x-middleware-rewrite")).toBe(`http://0.0.0.0:3000/website/${page}`);
      expect(response.headers.get("content-security-policy")).toContain("'strict-dynamic'");
    }
    expect(fetchSpy).not.toHaveBeenCalled();
    vi.unstubAllEnvs();
  });

  it("schreibt die Admin-Domain auch hinter der Bind-Adresse 0.0.0.0 auf /admin um", async () => {
    // Audit MAIN-FE-003: nextUrl.hostname ist hinter HOSTNAME=0.0.0.0 die Bind-Adresse.
    vi.stubEnv("TRAEFIK_ADMIN_DOMAIN", "admin.example.ch");
    vi.resetModules();
    const { proxy: adminProxy } = await import("./proxy");
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ authenticated: true }), { status: 200 }));

    const response = await adminProxy(new NextRequest("http://0.0.0.0:3000/", { headers: { host: "admin.example.ch" } }));

    expect(response.headers.get("x-middleware-rewrite")).toBe("http://0.0.0.0:3000/admin");
    vi.unstubAllEnvs();
  });

  describe("Admin nur auf der Admin-Domain (SEC-AUTH-001)", () => {
    async function adminProxy() {
      vi.stubEnv("TRAEFIK_ADMIN_DOMAIN", "admin.example.ch");
      vi.resetModules();
      return (await import("./proxy")).proxy;
    }
    afterEach(() => vi.unstubAllEnvs());

    it.each([
      ["Hauptdomain", "app.example.ch", "/admin"],
      ["Hauptdomain, Unterseite", "app.example.ch", "/admin/tenants"],
      ["Login-Seite", "app.example.ch", "/admin/login"],
      ["Mandanten-Domain", "verein.example.org", "/admin/system"]
    ])("liefert /admin auf %s nicht aus (404)", async (_label, host, path) => {
      const proxyForAdmin = await adminProxy();
      const fetchSpy = unauthenticatedBackend();

      const response = await proxyForAdmin(new NextRequest(`http://0.0.0.0:3000${path}`, { headers: { host } }));

      expect(response.status).toBe(404);
      expect(response.headers.get("x-middleware-rewrite")).toBeNull();
      expect(fetchSpy).not.toHaveBeenCalled();
    });

    it("lässt Pfade, die nur mit admin beginnen, auf der Hauptdomain durch", async () => {
      const proxyForAdmin = await adminProxy();
      unauthenticatedBackend();

      const response = await proxyForAdmin(new NextRequest("http://0.0.0.0:3000/administration", { headers: { host: "app.example.ch" } }));

      expect(response.status).not.toBe(404);
    });

    it("reicht Gate-Header und Host bei der Admin-Sitzungsprüfung weiter", async () => {
      const proxyForAdmin = await adminProxy();
      const fetchSpy = vi
        .spyOn(globalThis, "fetch")
        .mockResolvedValue(new Response(JSON.stringify({ authenticated: true }), { status: 200 }));

      const response = await proxyForAdmin(
        new NextRequest("http://0.0.0.0:3000/tenants", {
          headers: { host: "admin.example.ch:8443", "x-hocx-admin-gate": "gate-value", cookie: "hocx_admin_session=x" }
        })
      );

      expect(response.status).toBe(200);
      expect(response.headers.get("x-middleware-rewrite")).toBe("http://0.0.0.0:3000/admin/tenants");
      const [url, init] = fetchSpy.mock.calls[0];
      expect(String(url)).toMatch(/\/api\/admin\/auth\/session$/);
      expect(init?.headers).toEqual({
        "x-hocx-admin-gate": "gate-value",
        "x-forwarded-host": "admin.example.ch:8443",
        Cookie: "hocx_admin_session=x"
      });
    });

    it("liefert /favicon.ico auf der Admin-Domain als Konsolen-Icon, sonst das App-Favicon, ohne Sitzungsprüfung", async () => {
      const proxyForAdmin = await adminProxy();
      const fetchSpy = unauthenticatedBackend();

      const admin = await proxyForAdmin(new NextRequest("http://0.0.0.0:3000/favicon.ico", { headers: { host: "admin.example.ch" } }));
      expect(admin.headers.get("x-middleware-rewrite")).toBe("http://0.0.0.0:3000/icons/console/favicon.ico");
      expect(admin.headers.get("location")).toBeNull();

      const app = await proxyForAdmin(new NextRequest("http://0.0.0.0:3000/favicon.ico", { headers: { host: "app.example.ch" } }));
      expect(app.headers.get("x-middleware-rewrite")).toBeNull();
      expect(app.headers.get("location")).toBeNull();
      expect(app.status).toBe(200);
      expect(fetchSpy).not.toHaveBeenCalled();
    });

    it("schickt bei Seiten der Haupt-App keinen Gate-Header mit", async () => {
      const proxyForAdmin = await adminProxy();
      const fetchSpy = unauthenticatedBackend();

      await proxyForAdmin(
        new NextRequest("http://0.0.0.0:3000/photos", { headers: { host: "app.example.ch", "x-hocx-admin-gate": "von-aussen" } })
      );

      const [, init] = fetchSpy.mock.calls[0];
      expect(JSON.stringify(init?.headers ?? {})).not.toContain("x-hocx-admin-gate");
    });
  });

  describe("getrennte Frontend-Prozesse (Review M3, HOCX_FRONTEND_ROLE)", () => {
    async function proxyWithRole(role: string) {
      vi.stubEnv("TRAEFIK_ADMIN_DOMAIN", "admin.example.ch");
      vi.stubEnv("HOCX_FRONTEND_ROLE", role);
      vi.resetModules();
      return (await import("./proxy")).proxy;
    }
    afterEach(() => vi.unstubAllEnvs());

    it("das öffentliche Frontend liefert /admin nie aus, auch nicht auf der Admin-Domain", async () => {
      const publicProxy = await proxyWithRole("public");
      const fetchSpy = unauthenticatedBackend();
      for (const [host, path] of [["admin.example.ch", "/admin"], ["admin.example.ch", "/"], ["app.example.ch", "/admin/login"]]) {
        const response = await publicProxy(new NextRequest(`http://0.0.0.0:3000${path}`, { headers: { host, "x-hocx-admin-gate": "g" } }));
        expect(response.status).toBe(404);
      }
      expect(fetchSpy).not.toHaveBeenCalled();
    });

    it("das Admin-Frontend bedient nur die Admin-Domain und schreibt alles auf /admin um", async () => {
      const adminProxy = await proxyWithRole("admin");
      vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ authenticated: true }), { status: 200 }));

      const other = await adminProxy(new NextRequest("http://0.0.0.0:3000/admin", { headers: { host: "app.example.ch" } }));
      expect(other.status).toBe(404);
      const own = await adminProxy(new NextRequest("http://0.0.0.0:3000/login", { headers: { host: "admin.example.ch" } }));
      expect(own.headers.get("x-middleware-rewrite")).toBe("http://0.0.0.0:3000/admin/login");
      const icon = await adminProxy(new NextRequest("http://0.0.0.0:3000/favicon.ico", { headers: { host: "admin.example.ch" } }));
      expect(icon.headers.get("x-middleware-rewrite")).toBe("http://0.0.0.0:3000/icons/console/favicon.ico");
    });
  });

  it("rendert bei haengendem Backend nach dem Timeout normal statt zu blockieren", async () => {
    // Audit MAIN-FE-002: der Session-Check traegt ein Timeout-Signal; laeuft es ab, gilt der
    // Status als unbekannt (null) und die Seite rendert ohne Umleitung.
    const timeoutSpy = vi.spyOn(AbortSignal, "timeout");
    vi.spyOn(globalThis, "fetch").mockImplementation((_input, init) => new Promise((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => reject(new DOMException("timed out", "TimeoutError")));
    }));
    const controller = new AbortController();
    timeoutSpy.mockReturnValue(controller.signal);

    const pending = proxy(new NextRequest("https://app.example.ch/photos"));
    expect(timeoutSpy).toHaveBeenCalledWith(5_000);
    controller.abort();
    const response = await pending;

    expect(response.headers.get("location")).toBeNull();
    expect(response.headers.get("x-middleware-next")).toBe("1");
  });
});
