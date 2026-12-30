import { clientMessage, type ClientMessageKey } from "@/lib/i18n/client-messages";

export const internalApiUrl = process.env.INTERNAL_API_URL ?? process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
// Browser-seitige Aufrufe laufen immer same-origin (relative Pfade), damit sie auf jeder
// Domain (Hauptdomain oder Mandanten-Custom-Domain) automatisch gegen die richtige Origin
// gehen und das dort gescopte Session-Cookie mitgeschickt wird.
const publicApiUrl = "";
export const browserApiBaseUrl = publicApiUrl;

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly kind: "offline" | "timeout" | "backend" | "auth" | "validation" | "conflict",
    public readonly status?: number,
    /** Strukturiertes `detail` des Backends (z. B. lock_version bei 409, Diagnosen bei 422). */
    public readonly detail?: unknown
  ) {
    super(message);
  }
}

// Obergrenze fuer serverseitige Backend-Aufrufe aus Server-Components (Audit MAIN-FE-002).
export const SERVER_FETCH_TIMEOUT_MS = 30_000;
// Standard-Timeout fuer Browser-Aufrufe und die laengere Variante fuer Endpunkte, die serverseitig
// lange arbeiten (LaTeX-PDF-Export, Word-/CSV-/Katalog-Import, Mandanten-Klon). Mit dem Standard
// brach der Client nach 15 s ab, waehrend der Server die Aktion erfolgreich zu Ende fuehrte -
// Fehlermeldung trotz Erfolg und doppelte Importe bei Wiederholung (Audit MAIN-FE-004).
export const DEFAULT_BROWSER_TIMEOUT_MS = 15_000;
export const LONG_RUNNING_TIMEOUT_MS = 5 * 60_000;

export type BrowserApiFetchInit = RequestInit & {
  timeoutMs?: number;
  /** Bei 403 step_up_required nicht nach dem Faktor fragen (der Step-up-Dialog selbst). */
  skipStepUp?: boolean;
  /** Erklärung im Step-up-Dialog (warum hier bestätigt wird); ohne: Standardtext. */
  stepUpDescription?: string;
};

// Step-up (Auth-Audit 2026-11-20, SEC-AUTH-010): verlangt das Backend für eine kritische Aktion
// eine frische Anmeldung (403 step_up_required), fragt der registrierte Dialog den Faktor ab und
// die Aktion wird einmal wiederholt. Registriert von StepUpProvider (contexts/step-up-context.tsx).
// reason: Grund aus dem Backend (z. B. "location_changed" bei Sitzungsnutzung aus anderem Land/Netz,
// backend auth_security/session_location.py) - der Dialog zeigt dann eine eigene Erklärung.
//
// Faktor-Bestätigung im Vorgang (1.13, backend auth_security/action_confirm.py): meldet das Backend
// 403 action_confirmation_required, bestätigt der Dialog den Faktor gebunden an genau diese Anfrage
// (Methode, Pfad, SHA-256 des Bodys) und liefert ein Einmal-Token; die Wiederholung schickt es im
// Header X-Hocx-Confirm. Ein Zeitfenster gibt es dafür nicht: jede solche Aktion fragt neu.
export type StepUpBinding = { method: string; path: string; body_sha256: string };
type StepUpHandler = (description?: string, reason?: string, binding?: StepUpBinding) => Promise<boolean | string>;
let stepUpHandler: StepUpHandler | null = null;

export const CONFIRM_HEADER = "X-Hocx-Confirm";

/** Faktor abfragen lassen (true = bestätigt). Für Aufrufe ausserhalb von browserApiFetch (Downloads). */
export async function requestStepUp(description?: string): Promise<boolean> {
  return stepUpHandler ? Boolean(await stepUpHandler(description)) : false;
}

/** Bestätigung für genau diese Anfrage (1.13): Einmal-Token oder null (abgebrochen/nicht möglich). */
export async function requestActionConfirmation(binding: StepUpBinding, description?: string): Promise<string | null> {
  if (!stepUpHandler) return null;
  const result = await stepUpHandler(description, "action", binding);
  return typeof result === "string" && result ? result : null;
}

async function sha256Hex(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

/** Bindung einer Anfrage: Methode, Pfad ohne Query, SHA-256 des Bodys (leer = Hash von ""). Nur für
 * Text-Bodys (JSON); FormData/Blob lassen sich nicht binden (null). */
export async function bindingFor(method: string | undefined, path: string, body: BodyInit | null | undefined): Promise<StepUpBinding | null> {
  if (body !== undefined && body !== null && typeof body !== "string") return null;
  return { method: (method ?? "GET").toUpperCase(), path: path.split("?")[0].split("#")[0], body_sha256: await sha256Hex(body ?? "") };
}

function plainHeaders(headers: HeadersInit | undefined): Record<string, string> {
  if (!headers) return {};
  if (headers instanceof Headers) return Object.fromEntries(headers.entries());
  if (Array.isArray(headers)) return Object.fromEntries(headers);
  return { ...headers };
}

// Plattform-Admin-Panel (backend app/core/admin_step_up.py): kritische Admin-Aktionen verlangen je
// Anfrage eine Passkey-Bestätigung (403 admin_step_up_required mit `purpose`). Der von AdminShell
// registrierte Handler (lib/admin-step-up.ts::adminStepUpRetryHeaders) prüft die Antwort, startet die
// WebAuthn-Abfrage gebunden an Methode, Pfad und Body und liefert die Header für genau einen zweiten
// Versuch (null = nicht zuständig). So braucht kein Knopf den Zweck selbst zu kennen (1.17: Konsole ›
// Assistent zeigte sonst nur den Fehler-Toast). Die Logik liegt bewusst im Admin-Modul, nicht hier:
// dieser Client steckt in jedem Bundle.
type AdminStepUpHandler = (path: string, init: RequestInit, responseBody: string) => Promise<HeadersInit | null>;
let adminStepUpHandler: AdminStepUpHandler | null = null;

export function setAdminStepUpHandler(handler: AdminStepUpHandler | null): () => void {
  adminStepUpHandler = handler;
  return () => {
    if (adminStepUpHandler === handler) adminStepUpHandler = null;
  };
}

// Vier-Augen (1.20, RBAC Phase 1 RB3): eine Admin-Aktion der Vier-Augen-Liste antwortet nach der
// Passkey-Bestätigung mit 409 admin_approval_required (Antrag angelegt). Der von AdminShell
// registrierte Handler zeigt den Antrag (Code, nächster Schritt); der Aufrufer bekommt den Fehler wie
// bisher (sein Toast nennt den kurzen Grund).
type AdminApprovalHandler = (responseBody: string) => void;
let adminApprovalHandler: AdminApprovalHandler | null = null;

export function setAdminApprovalHandler(handler: AdminApprovalHandler | null): () => void {
  adminApprovalHandler = handler;
  return () => {
    if (adminApprovalHandler === handler) adminApprovalHandler = null;
  };
}

/** Antwort einer Admin-Anfrage an den Vier-Augen-Handler geben (auch für Downloads ausserhalb browserApiFetch). */
export function notifyAdminApproval(status: number, responseBody: string): void {
  if (status === 409 && adminApprovalHandler && detailCode(responseBody) === "admin_approval_required") adminApprovalHandler(responseBody);
}

export function setStepUpHandler(handler: StepUpHandler | null): () => void {
  stepUpHandler = handler;
  return () => {
    if (stepUpHandler === handler) stepUpHandler = null;
  };
}

// Ergebnis eines serverseitigen Backend-Aufrufs mit Unterscheidung «Backend hat geantwortet, aber
// nicht mit 2xx» (status) und «Backend nicht erreichbar» (unreachable) - z. B. für die Fehlerseite
// der Admin-Konsole (lib/api/admin-server.ts).
export type BackendFetchResult<T> = { ok: true; data: T } | { ok: false; status: number | null };

export async function backendFetch<T>(path: string, init?: RequestInit): Promise<T | null> {
  const result = await backendFetchResult<T>(path, init);
  return result.ok ? result.data : null;
}

export async function backendFetchResult<T>(path: string, init?: RequestInit): Promise<BackendFetchResult<T>> {
  // Not shared with abgabebox-frontend/lib/api.ts's fetchJson (see that file's comment,
  // audit finding E-Niedrig-4): that app's public endpoints need neither the session-cookie
  // forwarding nor the retry below, so keeping them separate avoids forcing a shared
  // package on two otherwise-independently-deployed Next.js apps.
  // Ein einzelner Retry bei einem echten Netzwerkfehler (nicht bei einer regulären HTTP-
  // Fehlerantwort): Node's fetch-Verbindungspool zum Backend-Container reused Sockets, die das
  // Backend zeitgleich schon als idle geschlossen haben kann ("ECONNRESET"/"socket hang up") -
  // das war die Ursache eines Login-Loops, weil requireSession() ein fehlgeschlagenes
  // Session-Fetch bisher wie "nicht eingeloggt" behandelt hat. Ein Retry mit frischer Verbindung
  // behebt diese Klasse von Fehlern zuverlässig, ohne echte Auth-Fehler zu verschleiern.
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const response = await fetch(`${internalApiUrl}${path}`, {
        ...init,
        // Ohne Timeout blockierte ein haengendes (nicht ablehnendes) Backend jeden Seiten-Render
        // bis zum undici-Default von ~300 s (Audit MAIN-FE-002).
        signal: init?.signal ?? AbortSignal.timeout(SERVER_FETCH_TIMEOUT_MS),
        cache: "no-store"
      });

      if (!response.ok) {
        console.error(`[backendFetch] ${init?.method ?? "GET"} ${path} → HTTP ${response.status}`);
        return { ok: false, status: response.status };
      }

      return { ok: true, data: (await response.json()) as T };
    } catch (err) {
      // Retry nur fuer echte Verbindungsfehler; ein Timeout wuerde die Wartezeit nur verdoppeln.
      const timedOut = err instanceof DOMException && err.name === "TimeoutError";
      if (attempt === 0 && !timedOut) continue;
      console.error(`[backendFetch] ${init?.method ?? "GET"} ${path} → network error:`, err);
      return { ok: false, status: null };
    }
  }
  return { ok: false, status: null };
}

// Live-Zusammenarbeit (Collaboration 1.7): WS-Verbindung des offenen Protokoll-Editors. Schreibende
// Aufrufe nennen sie im Header X-Collab-Connection; der Server sendet sie im Live-Ereignis mit, damit
// genau dieser Editor sein eigenes Ereignis überspringt - andere Tabs derselben Person übernehmen es.
let collabConnectionId: string | null = null;

/** Gesetzt vom Hook useProtocolCollaboration (null beim Verlassen des Editors). */
export function setCollabConnectionId(connectionId: string | null): void {
  collabConnectionId = connectionId;
}

function withCollabHeader(headers: HeadersInit | undefined): HeadersInit | undefined {
  if (!collabConnectionId) return headers;
  const merged = new Headers(headers);
  merged.set("X-Collab-Connection", collabConnectionId);
  return merged;
}

export async function browserApiFetch<T>(path: string, options?: BrowserApiFetchInit): Promise<T> {
  const { timeoutMs, skipStepUp, stepUpDescription, ...init } = options ?? {};
  const isFormData = typeof FormData !== "undefined" && init.body instanceof FormData;
  if (typeof navigator !== "undefined" && !navigator.onLine) throw new ApiError(clientMessage("offline"), "offline");
  let response: Response;
  try {
    response = await fetch(`${publicApiUrl}${path}`, {
      ...init,
      signal: init.signal ?? AbortSignal.timeout(timeoutMs ?? DEFAULT_BROWSER_TIMEOUT_MS),
      credentials: "include",
      headers: withCollabHeader(isFormData ? init.headers : { "Content-Type": "application/json", ...(init.headers ?? {}) })
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "TimeoutError") throw new ApiError(clientMessage("timeout"), "timeout");
    throw new ApiError(clientMessage("unreachable"), "backend");
  }

  if (!response.ok) {
    const body = await response.text();
    // Volle Wartung (serverseitige Sperre): angemeldete Benutzer sehen die Wartungsansicht
    // statt einer Anwendung, deren Aufrufe scheitern. Admin-Aufrufe sind davon nie betroffen.
    if (response.status === 503 && typeof window !== "undefined" && !path.startsWith("/api/admin")) {
      const code = errorCode(body);
      if (code === "maintenance") window.location.assign("/maintenance");
      // Überlast: neue Nutzer von Abos mit niedriger Priorität warten auf /overload (db_admission.py).
      if (code === "overloaded" && window.location.pathname !== "/overload") {
        window.location.assign(overloadPath(`${window.location.pathname}${window.location.search}`));
      }
    }
    // MFA-Pflicht der Organisation, aber noch kein Faktor: der Login führt direkt in die
    // Einrichtung (backend core/security.py, mfa_service.prepare_login).
    if (response.status === 403 && typeof window !== "undefined" && detailCode(body) === "mfa_setup_required"
      && window.location.pathname !== "/login") {
      window.location.assign("/login?reason=mfa_setup_required");
    }
    // Passkey-Pflicht der Organisation (1.13): die Sitzung entstand ohne Passkey - neu anmelden
    if (response.status === 403 && typeof window !== "undefined" && detailCode(body) === "passkey_required"
      && window.location.pathname !== "/login") {
      window.location.assign("/login?reason=passkey_required");
    }
    // Gerätegebundene Sitzung (DBSC, 1.14, enforce): Sitzung beendet - neu anmelden, mit Hinweis
    if (response.status === 403 && typeof window !== "undefined" && detailCode(body) === "device_binding_required"
      && window.location.pathname !== "/login") {
      window.location.assign("/login?reason=device_binding_required");
    }
    if (response.status === 403 && !skipStepUp && stepUpHandler && detailCode(body) === "step_up_required") {
      if (await stepUpHandler(stepUpDescription, detailReason(body) ?? undefined)) {
        return browserApiFetch<T>(path, { ...options, skipStepUp: true });
      }
    }
    // Admin-Passkey (siehe setAdminStepUpHandler)
    const adminHeaders = response.status === 403 && !skipStepUp && adminStepUpHandler ? await adminStepUpHandler(path, init, body) : null;
    if (adminHeaders) return browserApiFetch<T>(path, { ...options, skipStepUp: true, headers: adminHeaders });
    notifyAdminApproval(response.status, body);
    if (response.status === 403 && !skipStepUp && stepUpHandler && detailCode(body) === "action_confirmation_required") {
      const binding = await bindingFor(init.method, path, init.body);
      const token = binding ? await requestActionConfirmation(binding, stepUpDescription) : null;
      if (token) {
        return browserApiFetch<T>(path, { ...options, skipStepUp: true, headers: { ...plainHeaders(init.headers), [CONFIRM_HEADER]: token } });
      }
    }
    throw errorFromResponse(response.status, body);
  }

  if (response.status === 204 || response.headers.get("content-length") === "0") {
    return null as T;
  }
  return (await response.json()) as T;
}

function errorCode(text: string): string | null {
  try {
    const code = JSON.parse(text)?.code;
    return typeof code === "string" ? code : null;
  } catch {
    return null;
  }
}

/** Grund aus einer HTTPException mit detail={code, reason, message} (z. B. Step-up). */
export function detailReason(text: string): string | null {
  try {
    const reason = JSON.parse(text)?.detail?.reason;
    return typeof reason === "string" ? reason : null;
  } catch {
    return null;
  }
}

/** Code aus einer HTTPException mit detail={code, message}. */
export function detailCode(text: string): string | null {
  try {
    const code = JSON.parse(text)?.detail?.code;
    return typeof code === "string" ? code : null;
  } catch {
    return null;
  }
}

/** Überlast-Ansicht mit Rücksprungziel (nur relative Pfade, siehe safeReturnPath). */
export function overloadPath(from: string): string {
  return `/overload?from=${encodeURIComponent(from)}`;
}

/** Rücksprung nach der Überlast-Ansicht: nur eigene, relative Pfade (kein Open Redirect). Der
 * URL-Parser entfernt Tab/Zeilenumbruch und liest einen Backslash als "/" - daher Steuerzeichen und
 * Backslashes ablehnen und das Ergebnis zusätzlich gegen die eigene Origin auflösen. */
export function safeReturnPath(from: string | null | undefined): string {
  if (!from || !from.startsWith("/") || /[\u0000-\u001f\u007f\\\\]/.test(from)) return "/";
  const origin = "https://hocx.invalid";
  let url: URL;
  try {
    url = new URL(from, origin);
  } catch {
    return "/";
  }
  if (url.origin !== origin || url.pathname.startsWith("/overload")) return "/";
  return `${url.pathname}${url.search}${url.hash}`;
}

// Codes der zentralen 403-Prüfungen (backend app/core/security.py: permission_denied,
// require_feature). Ihre Texte («Permission required», «Feature 'custom_domain' nicht gebucht»)
// landeten roh im Toast; hier für jede Seite zentral in die UI-Sprache übersetzt.
const CENTRAL_FORBIDDEN = new Map<string, ClientMessageKey>([
  ["permission_required", "permissionRequired"],
  // 1.13: Bestätigung abgebrochen bzw. Sperrfrist nach «Passwort vergessen» ohne zweiten Faktor
  ["action_confirmation_required", "actionConfirmationRequired"],
  ["reset_cooldown", "resetCooldown"],
  ["factor_cooldown", "factorCooldown"],
  ["passkey_required", "passkeyRequired"],
  ["device_binding_required", "deviceBindingRequired"],
  ["feature_not_booked", "featureNotBooked"],
  ["feature_read_only", "featureReadOnly"],
]);

function errorFromResponse(status: number, text: string): ApiError {
  let message = text || `Request failed with status ${status}`;
  let detail: unknown;
  try {
    const json = JSON.parse(text);
    if (json?.detail) {
      detail = json.detail;
      if (typeof json.detail === "string") {
        message = json.detail;
      } else if (!Array.isArray(json.detail) && typeof json.detail.message === "string") {
        const central = status === 403 && typeof json.detail.code === "string" ? CENTRAL_FORBIDDEN.get(json.detail.code) : undefined;
        message = central ? clientMessage(central) : json.detail.message;
      } else if (Array.isArray(json.detail)) {
        message = json.detail
          .map((e: { msg?: string; loc?: string[] }) => {
            const field = e.loc ? e.loc.filter((l) => l !== "body").join(".") : null;
            return field ? `${field}: ${e.msg ?? e}` : (e.msg ?? String(e));
          })
          .join(" · ");
      }
    }
  } catch {
    // keep raw text if not parseable JSON
  }
  const kind = status === 401 || status === 403 ? "auth"
    : status === 409 ? "conflict"
    : status >= 500 ? "backend" : "validation";
  return new ApiError(message, kind, status, detail);
}

// POSTs a FormData body like browserApiFetch, but over XMLHttpRequest: fetch() has no
// upload-progress events, and for a multi-GB ZIP the user needs to see how far the byte
// transfer has got. Same error mapping as browserApiFetch.
export function browserApiUpload<T>(
  path: string,
  body: FormData,
  options: { timeoutMs: number; onProgress?: (loaded: number, total: number) => void; signal?: AbortSignal; headers?: Record<string, string> },
): Promise<T> {
  if (typeof navigator !== "undefined" && !navigator.onLine) return Promise.reject(new ApiError(clientMessage("offline"), "offline"));
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${publicApiUrl}${path}`);
    xhr.withCredentials = true;
    for (const [name, value] of Object.entries(options.headers ?? {})) xhr.setRequestHeader(name, value);
    xhr.timeout = options.timeoutMs;
    if (options.onProgress) {
      const onProgress = options.onProgress;
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable) onProgress(event.loaded, event.total);
      };
    }
    xhr.onload = () => {
      if (xhr.status < 200 || xhr.status >= 300) {
        reject(errorFromResponse(xhr.status, xhr.responseText));
        return;
      }
      if (xhr.status === 204 || !xhr.responseText) {
        resolve(null as T);
        return;
      }
      try {
        resolve(JSON.parse(xhr.responseText) as T);
      } catch {
        reject(new ApiError(clientMessage("invalidResponse"), "backend", xhr.status));
      }
    };
    xhr.ontimeout = () => reject(new ApiError(clientMessage("timeout"), "timeout"));
    xhr.onerror = () => reject(new ApiError(clientMessage("unreachable"), "backend"));
    xhr.onabort = () => reject(new DOMException("Upload abgebrochen", "AbortError"));
    if (options.signal) {
      if (options.signal.aborted) {
        xhr.abort();
        return;
      }
      options.signal.addEventListener("abort", () => xhr.abort(), { once: true });
    }
    xhr.send(body);
  });
}
