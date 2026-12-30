import { NextRequest, NextResponse } from "next/server";

import { adminAllowedOnHost, adminGateForwardHeaders, frontendRole, isAdminPagePath } from "@/lib/admin-gate";
import { clientIpHeaders } from "@/lib/api/client-ip-signature";
import {
  claudeConsentFormActions,
  contentSecurityPolicy,
  createNonce,
  cspVariantFor,
  GOOGLE_PICKER_PATH,
  NONCE_HEADER,
  pickerHostFrom,
} from "@/lib/csp";

// Auth-Gating lief bisher ausschliesslich in den Server-Components selbst (requireSession()/
// requireAdminSession(), siehe lib/api/server.ts + admin-server.ts) über redirect(). Next.js
// cached das Ergebnis eines Server-Component-Renders (inkl. eines darin ausgelösten redirect())
// aber im client-seitigen Router-Cache - landete dort einmal (z.B. durch einen kurzen
// Backend-Hänger) ein redirect("/login"), wurde dieser bei jeder weiteren Soft-Navigation zu "/"
// aus dem Cache wiederholt, OHNE requireSession() erneut auszuführen - selbst wenn die Session
// laengst wieder gueltig war. Kombiniert mit der Login-Seite, die bei gueltiger Session sofort
// zurueck zu "/" navigiert, ergab das einen Loop, der sich nie von selbst aufloeste (nur ein
// harter Reload leert den Router-Cache).
//
// Middleware läuft dagegen bei JEDEM Request frisch (kein Router-Cache), daher hier die
// eigentliche Weiterleitungs-Entscheidung treffen. Bei einem nicht eindeutigen Ergebnis (Backend
// nicht erreichbar) NICHT umleiten - das übernimmt weiterhin requireSession()/
// requireAdminSession() serverseitig (die dann bewusst einen Error werfen statt umzuleiten, siehe
// dort), damit ein Infrastruktur-Hänger nie mit "nicht eingeloggt" verwechselt wird.
//
// Wichtig: diese Middleware allein hat den Loop NICHT vollständig behoben. Die eigentliche
// Hauptursache war, dass uvicorn unter echter Nebenläufigkeit (mehrere gleichzeitige neue
// TCP-Verbindungen direkt gegen Port 8000, wie sie bei jedem Seitenaufruf mit mehreren
// parallelen serverseitigen Fetches entstehen) nachweislich gelegentlich die falsche Antwort für
// eine gültige Session zurückgab - reproduzierbar mit echten parallelen curl-Requests direkt
// gegen den Container, aber NIE über Traefik/den öffentlichen Domain-Pfad. Der eigentliche Fix
// war damals, INTERNAL_API_URL auf die öffentliche Domain zu setzen. Das gilt nicht mehr: im Release
// ist INTERNAL_API_URL immer intern (http://backend:8000, von scripts/deploy.sh erzwungen), weil der
// Next-Server bei Admin-Aufrufen den Gate-Header dorthin weiterreicht (SEC-AUTH-001, Review L2).
// Diese Middleware bleibt als Absicherung gegen die Router-Cache-Replay-Problematik oben bestehen.
const internalApiUrl = process.env.INTERNAL_API_URL ?? process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

// Lets admin.hocx.ch serve the whole admin panel at its own root instead of requiring
// operators to know about the /admin path prefix (audit finding, 2026-09-02). Traefik
// routes the admin domain to this same frontend service for every path (see
// docker-compose.release.yml's hocx-admin-frontend router), but only the URL path - not
// the hostname - previously decided admin vs. customer routing here. admin.hocx.ch/ fell
// through to the customer app's own "/" (unauthenticated -> redirect to the customer
// "/login"), whose domain-canonicalization redirect (app/login/page.tsx) then bounced the
// browser straight to the main app domain - a client-side-only effect invisible to curl,
// which made it look like a routing bug in Traefik or the browser instead.
const adminDomain = process.env.TRAEFIK_ADMIN_DOMAIN;

// Review M3: Im Release laufen öffentliches Frontend (HOCX_FRONTEND_ROLE=public) und Admin-Frontend
// (=admin, eigener Dienst admin-frontend, nur hinter dem Admin-Entrypoint) als getrennte Prozesse.
// Ohne Angabe (Entwicklung, E2E) entscheidet wie bisher der Host.
const processKind = frontendRole();

// Oeffentliche Website (Landing Page) auf eigener Domain, typischerweise der Hauptdomain:
// Traefik routet sie auf denselben Frontend-Service, hier wird jeder Pfad analog zur
// Admin-Domain auf /website umgeschrieben. Die Seite braucht keine Session.
const websiteDomain = process.env.TRAEFIK_WEBSITE_DOMAIN;
const WEBSITE_PATH = "/website";

// Eigene Origin des Google Pickers (Datei-Import, Security-Review 1.6): dort nur /google-picker, ohne
// Sitzungsprüfung (es gibt dort keine hocX-Sitzung - Cookies sind host-only) und als einzige Seite mit
// gelockerter CSP. Ohne Variable gibt es die Seite nirgends (Google Drive wird dann nicht angeboten).
const pickerHost = pickerHostFrom(process.env.CLOUD_IMPORT_PICKER_DOMAIN);

// Zustimmungsseite «Claude verbinden» (/claude-connect): ihr Rücksprung ist ein Formular-POST an den
// Connector-Dienst (CLAUDE_CONNECTOR_DOMAIN), der danach an Claude weiterleitet. Nur diese Seite
// bekommt dafür eine erweiterte `form-action` (lib/csp.ts), alle anderen behalten 'self'.
const claudeFormActions = claudeConsentFormActions(process.env.CLAUDE_CONNECTOR_DOMAIN, process.env.CLAUDE_ALLOWED_REDIRECT_URIS);

// Favicon der hocX Konsole (public/icons/console, app/admin/layout.tsx)
export const CONSOLE_FAVICON_PATH = "/icons/console/favicon.ico";

// Ohne Timeout hielt ein haengendes (nicht ablehnendes) Backend jeden Seiten-Request bis zum
// undici-Default (~300 s) fest, statt in den vorgesehenen null-Pfad zu laufen (Audit MAIN-FE-002).
export const SESSION_CHECK_TIMEOUT_MS = 5_000;

async function isAuthenticated(
  cookie: string,
  sessionPath: string,
  extraHeaders: Record<string, string> = {}
): Promise<boolean | "overloaded" | "device_binding_required" | null> {
  try {
    // Nur Ja/Nein gefragt: das Backend berechnet dafür keinen Domain-Wechsel-Link (F-193; nur App-Sitzung)
    const probe: Record<string, string> = sessionPath === "/api/auth/session" ? { "X-Hocx-Session-Probe": "1" } : {};
    const headers = { ...extraHeaders, ...probe, ...(cookie ? { Cookie: cookie } : {}) };
    const res = await fetch(`${internalApiUrl}${sessionPath}`, {
      headers,
      cache: "no-store",
      signal: AbortSignal.timeout(SESSION_CHECK_TIMEOUT_MS)
    });
    if (res.status === 503 && (await isOverloadedResponse(res))) {
      return "overloaded";
    }
    if (!res.ok) {
      return null;
    }
    const data = (await res.json()) as { authenticated?: boolean; ended_reason?: string | null };
    // Gerätegebundene Sitzung (DBSC, 1.14, enforce) eben beendet: Login mit kurzem Hinweis
    if (data.authenticated !== true && data.ended_reason === "device_binding_required") {
      return "device_binding_required";
    }
    return data.authenticated === true;
  } catch {
    return null;
  }
}

// Überlast-Schutz des Backends (db_admission.py): neue Nutzer von Abos mit niedriger Priorität
// bekommen 503 "overloaded" und sehen /overload, bis wieder Platz ist.
async function isOverloadedResponse(res: Response): Promise<boolean> {
  try {
    return ((await res.json()) as { code?: string }).code === "overloaded";
  } catch {
    return false;
  }
}

export async function proxy(request: NextRequest) {
  // Nonce-CSP (MAIN-FE-013): auf Request (für Next und layout.tsx) und Antwort.
  const nonce = createNonce();
  // Gelockerte CSP nur für die Seite des Google Pickers auf ihrer eigenen Origin (lib/csp.ts), nie
  // auf der Admin-Domain (und nicht auf der Website-Domain, dort wird jeder Pfad nach /website umgeschrieben)
  const cspHost = request.headers.get("host")?.split(":")[0]?.toLowerCase();
  const variant =
    processKind === "admin" || (!!adminDomain && cspHost === adminDomain) || (!!websiteDomain && cspHost === websiteDomain)
      ? "default"
      : cspVariantFor(cspHost, request.nextUrl.pathname, pickerHost, claudeFormActions.length > 0);
  const csp = contentSecurityPolicy(nonce, undefined, variant, claudeFormActions);
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set(NONCE_HEADER, nonce);
  requestHeaders.set("Content-Security-Policy", csp);
  const response = await route(request, requestHeaders);
  response.headers.set("Content-Security-Policy", csp);
  return response;
}

async function route(request: NextRequest, requestHeaders: Headers) {
  const { pathname, hostname } = request.nextUrl;

  // Host-Header statt nextUrl.hostname: hinter `HOSTNAME=0.0.0.0` (Dev-Server/standalone) liefert
  // nextUrl.hostname die Bind-Adresse statt der angefragten Domain.
  const requestHost = request.headers.get("host")?.split(":")[0] ?? hostname;
  if (processKind === "public" && (isAdminPagePath(pathname) || (!!adminDomain && requestHost === adminDomain))) {
    // Das öffentliche Frontend liefert das Admin-Panel nie aus, auf keiner Domain.
    return new NextResponse(null, { status: 404 });
  }
  if (processKind === "admin" && !adminAllowedOnHost(requestHost, adminDomain)) {
    // Das Admin-Frontend bedient nur die Admin-Domain.
    return new NextResponse(null, { status: 404 });
  }
  // Picker-Origin: nur die Picker-Seite, ohne Sitzungsprüfung. Auf jeder anderen Origin gibt es sie nicht.
  if (!!pickerHost && requestHost.toLowerCase() === pickerHost) {
    if (processKind === "admin" || pathname !== GOOGLE_PICKER_PATH) {
      return new NextResponse(null, { status: 404 });
    }
    return NextResponse.next({ request: { headers: requestHeaders } });
  }
  if (pathname === GOOGLE_PICKER_PATH || pathname.startsWith(`${GOOGLE_PICKER_PATH}/`)) {
    return new NextResponse(null, { status: 404 });
  }
  // Favicon der hocX Konsole (1.5.2): Browser fragen /favicon.ico teils direkt an, ohne die
  // <link rel="icon"> aus app/admin/layout.tsx zu lesen. Auf der Admin-Domain dann das Konsolen-Icon,
  // sonst das App-Favicon (app/favicon.ico). Ohne Sitzungsprüfung, wie bisher (stand im Matcher aus).
  if (pathname === "/favicon.ico") {
    if (processKind === "admin" || (!!adminDomain && requestHost === adminDomain)) {
      const iconUrl = request.nextUrl.clone();
      iconUrl.pathname = CONSOLE_FAVICON_PATH;
      return NextResponse.rewrite(iconUrl);
    }
    return NextResponse.next();
  }
  const isWebsiteHost = processKind !== "admin" && !!websiteDomain && requestHost === websiteDomain;
  const rewrittenPathname = isWebsiteHost
    ? pathname.startsWith(WEBSITE_PATH)
      ? pathname
      : `${WEBSITE_PATH}${pathname === "/" ? "" : pathname}`
    : (processKind === "admin" || (adminDomain && requestHost === adminDomain)) && !isAdminPagePath(pathname)
      ? `/admin${pathname === "/" ? "" : pathname}`
      : pathname;

  const isAdmin = isAdminPagePath(rewrittenPathname);
  // SEC-AUTH-001: das Admin-Panel gibt es nur auf der Admin-Domain (Traefik routet /admin ohnehin
  // nur dort hin; das hier greift, falls ein anderer Router es doch einmal durchlässt). Ohne
  // konfigurierte Admin-Domain (Entwicklung, E2E) bleibt es überall erreichbar.
  if (isAdmin && !adminAllowedOnHost(requestHost, adminDomain)) {
    return new NextResponse(null, { status: 404 });
  }
  const sessionPath = isAdmin ? "/api/admin/auth/session" : "/api/auth/session";
  const loginPath = isAdmin ? "/admin/login" : "/login";

  // Login pages used to be excluded from the middleware matcher entirely (see git history)
  // to avoid a redirect loop: unauthenticated on /login -> middleware redirects to /login
  // -> middleware runs again -> ... Now that the matcher below also needs to catch
  // admin.hocx.ch/login (so the rewrite above can map it to /admin/login), that exclusion
  // moved in here instead - skip only the auth-redirect check for the login path itself,
  // not the whole middleware, so the hostname rewrite still applies to it.
  // Öffentliche Freigabe-Links (/share/<token>) sind per Design ohne Login erreichbar - der
  // Token in der URL IST die Authentifizierung (siehe backend public_share.py). Ohne diese
  // Ausnahme landeten Empfänger ohne hocX-Konto auf /login statt bei den Fotos.
  // /maintenance ist die Wartungsansicht - während voller Wartung antwortet das Backend auf die
  // Sitzungsprüfung ohnehin mit 503, die Seite selbst braucht keine Session.
  // /auth/bridge: Bestätigung des Domain-Wechsels, der Besucher ist hier per Definition noch
  // nicht angemeldet (MAIN-SEC-006).
  // /auth/forgot-password und /auth/set-password: «Passwort vergessen» und Einladung, der Besucher
  // hat noch keine Sitzung (Einmal-Link im URL-Fragment, notifications/account.py im Backend).
  // /overload ist die Überlast-Ansicht - die Sitzungsprüfung selbst wird dort abgewiesen.
  // /pdf-loading ist der Platzhalter im neuen Tab, bis ein PDF fertig ist (use-pdf-export.ts):
  // ohne Daten, deshalb ohne Sitzungsprüfung (erscheint sofort, keine Last während des Renderns).
  const isPublicPath =
    rewrittenPathname === "/maintenance" ||
    rewrittenPathname === "/pdf-loading" ||
    rewrittenPathname === "/overload" ||
    rewrittenPathname === "/auth/bridge" ||
    rewrittenPathname === "/auth/forgot-password" ||
    rewrittenPathname === "/auth/set-password" ||
    // Login-Adresse bestätigen (1.10): Einmal-Link im Fragment, oft auf einem Gerät ohne Sitzung
    rewrittenPathname === "/auth/confirm-email" ||
    // «Das war ich nicht» (1.13): Einmal-Link im Fragment aus der Mail an die bisherige Adresse
    rewrittenPathname === "/auth/email-change-veto" ||
    // «Das war ich nicht» zu einem neuen zweiten Faktor (1.13), ebenfalls Einmal-Link im Fragment
    rewrittenPathname === "/auth/factor-veto" ||
    // Persönlicher Abgabe-Link (Token im URL-Fragment, backend public_submission_access.py)
    rewrittenPathname === "/abgabe/verwalten" ||
    // Persönlicher Termin-Link «An- oder abmelden» (1.19 D1, Token im Fragment, backend public_event_rsvp.py)
    rewrittenPathname === "/termin" ||
    // Persönlicher Auslagen-Link (1.20 K13 FU5, Token im Fragment, backend public_expense_link.py)
    rewrittenPathname === "/auslage" ||
    // Zustimmung «Claude verbinden»: Anfrage-ID im Fragment; ohne Sitzung merkt sich die Seite die
    // ID und schickt selbst auf /login (Redirect hier verlöre den Rücksprung). Zeigt ohne Sitzung nichts.
    rewrittenPathname === "/claude-connect" ||
    // Apple-Profil für «Pendenzen in Apple Erinnerungen» (1.9): Einmal-Ticket im Fragment, das iPhone
    // ist oft nicht angemeldet. Zeigt ohne Ticket nichts.
    rewrittenPathname === "/connections/apple-profile" ||
    rewrittenPathname === "/share" ||
    rewrittenPathname.startsWith("/share/") ||
    rewrittenPathname === WEBSITE_PATH ||
    rewrittenPathname.startsWith(`${WEBSITE_PATH}/`);
  if (rewrittenPathname !== loginPath && !isPublicPath) {
    const cookie = request.headers.get("cookie") ?? "";
    // Signierte Client-Adresse (1.13, RUNBOOK §38, lib/api/client-ip-signature.ts); ohne Secret leer
    const forwarded = {
      ...(isAdmin ? adminGateForwardHeaders(request.headers, internalApiUrl, processKind) : {}),
      ...clientIpHeaders(request.headers, "GET", sessionPath, internalApiUrl)
    };
    const authenticated = await isAuthenticated(cookie, sessionPath, forwarded);
    if (authenticated === false) {
      return NextResponse.redirect(new URL(loginPath, request.url));
    }
    if (authenticated === "device_binding_required") {
      // Die Anmeldeseite selbst prüft keine Sitzung (oben ausgenommen): keine Weiterleitungsschleife
      const loginUrl = new URL(loginPath, request.url);
      loginUrl.searchParams.set("reason", "device_binding_required");
      return NextResponse.redirect(loginUrl);
    }
    if (authenticated === "overloaded") {
      const overloadUrl = new URL("/overload", request.url);
      overloadUrl.searchParams.set("from", `${pathname}${request.nextUrl.search}`);
      return NextResponse.redirect(overloadUrl);
    }
  }
  // true oder null (Backend nicht sicher erreichbar) -> Seite normal rendern lassen; die
  // Server-Components validieren ohnehin nochmal und behandeln den Fehlerfall sauber.
  if (rewrittenPathname !== pathname) {
    // .clone() + set .pathname (rather than `new URL(rewrittenPathname, request.url)`)
    // so any query string on the original request survives the rewrite.
    const rewriteUrl = request.nextUrl.clone();
    rewriteUrl.pathname = rewrittenPathname;
    return NextResponse.rewrite(rewriteUrl, { request: { headers: requestHeaders } });
  }
  return NextResponse.next({ request: { headers: requestHeaders } });
}

export const config = {
  // manifest.webmanifest und icons/: die App-Installation lädt sie vor dem Login (app/manifest.ts).
  // favicon.ico läuft mit, damit die Admin-Domain das Konsolen-Icon bekommt (route() oben).
  matcher: ["/((?!api/|api$|_next/static|_next/image|robots\\.txt|\\.well-known/security\\.txt$|sitemap\\.xml|manifest\\.webmanifest|icons/).*)"]
};
