import { browserApiFetch } from "@/lib/api/client";

/**
 * «Termine und Pendenzen auf dem Gerät» (CalDAV, Backend routes/caldav_connections.py). Eine
 * Verbindung je Gerät = ein Konto mit den Sammlungen «Termine» (nur lesend) und/oder «Pendenzen»,
 * mit eigenem App-Passwort; das Passwort und das Einmal-Ticket für das Apple-Profil gibt es
 * nur in der Antwort auf Anlegen bzw. «Neues Passwort».
 */

export type CalDavWriteState = "on" | "off" | "blocked" | "no_permission";
export type CalDavClient = "apple" | "davx5" | "thunderbird" | "other";
export type CalDavDevice = "iphone" | "mac" | "other";
/** Abhaken für ein neues Gerät (GET /api/caldav-write-policy, 1.11): erlaubt, vom Verein gesperrt,
 * ohne eigene Berechtigung. Nach dem Anlegen gilt `write_state` der Verbindung. */
export type CalDavWritePolicy = "allowed" | "blocked" | "no_permission";

export type CalDavConnection = {
  id: string;
  name: string;
  list_name: string;
  username: string;
  todo_scope: "mine" | "all";
  filter_tags: string[];
  allow_complete: boolean;
  include_events: boolean;
  include_todos: boolean;
  event_list_name: string | null;
  event_filter_tags: string[];
  include_holidays: boolean;
  write_state: CalDavWriteState;
  status: "active" | "invalid";
  created_at: string;
  secret_created_at: string;
  last_accessed_at: string | null;
  last_client: CalDavClient | null;
  server_url: string;
  principal_url: string;
  list_url: string;
  /** Sammlung «Termine» (null = ausgeschaltet) */
  events_url: string | null;
};

export type CalDavCredentials = {
  connection: CalDavConnection;
  password: string;
  profile_token: string;
  profile_expires_at: string;
};

export type CalDavConnectionInput = {
  name: string;
  list_name: string;
  todo_scope: "mine" | "all";
  filter_tags: string[];
  allow_complete: boolean;
  include_events: boolean;
  include_todos: boolean;
  event_list_name: string | null;
  event_filter_tags: string[];
  include_holidays: boolean;
};

/** Eingabe für PATCH aus dem gespeicherten Stand (PATCH ersetzt alle Optionen). */
export function connectionInput(connection: CalDavConnection): CalDavConnectionInput {
  return {
    name: connection.name,
    list_name: connection.list_name,
    todo_scope: connection.todo_scope,
    filter_tags: connection.filter_tags,
    allow_complete: connection.allow_complete,
    include_events: connection.include_events,
    include_todos: connection.include_todos,
    event_list_name: connection.event_list_name,
    event_filter_tags: connection.event_filter_tags,
    include_holidays: connection.include_holidays,
  };
}

export const CALDAV_API = {
  connections: "/api/caldav-connections",
  connection: (id: string) => `/api/caldav-connections/${encodeURIComponent(id)}`,
  resetPassword: (id: string) => `/api/caldav-connections/${encodeURIComponent(id)}/reset-password`,
  preview: "/api/caldav-connections/preview",
  settings: "/api/caldav-settings",
  writePolicy: "/api/caldav-write-policy",
  tagOptions: "/api/calendar-feeds/tag-options",
  profile: "/api/public/caldav-profile",
} as const;

/** Seite, die der QR-Code öffnet (öffentlich, Token nur im Fragment). */
export const APPLE_PROFILE_PATH = "/connections/apple-profile";

export function createCalDavConnection(input: CalDavConnectionInput) {
  return browserApiFetch<CalDavCredentials>(CALDAV_API.connections, { method: "POST", body: JSON.stringify(input) });
}

export function updateCalDavConnection(id: string, input: CalDavConnectionInput) {
  return browserApiFetch<CalDavConnection>(CALDAV_API.connection(id), { method: "PATCH", body: JSON.stringify(input) });
}

export function fetchCalDavConnection(id: string) {
  return browserApiFetch<CalDavConnection>(CALDAV_API.connection(id));
}

export function resetCalDavPassword(id: string) {
  return browserApiFetch<CalDavCredentials>(CALDAV_API.resetPassword(id), { method: "POST" });
}

export function revokeCalDavConnection(id: string) {
  return browserApiFetch<void>(CALDAV_API.connection(id), { method: "DELETE" });
}

export function previewCalDav(todoScope: "mine" | "all", filterTags: string[]) {
  return browserApiFetch<{ count: number }>(CALDAV_API.preview, { method: "POST", body: JSON.stringify({ todo_scope: todoScope, filter_tags: filterTags }) });
}

/** Anzahl Termine, die mit diesen Filtern in der Sammlung «Termine» stünden. */
export function previewCalDavEvents(filterTags: string[], includeHolidays: boolean) {
  return browserApiFetch<{ count: number }>(CALDAV_API.preview, {
    method: "POST",
    body: JSON.stringify({ kind: "events", filter_tags: filterTags, include_holidays: includeHolidays }),
  });
}

/** QR-Code-Adresse: Ticket im Fragment, damit es in keinem Server-Log landet. */
export function appleProfileUrl(origin: string, token: string): string {
  return `${origin}${APPLE_PROFILE_PATH}#t=${encodeURIComponent(token)}`;
}

/** Ticket aus dem Fragment (#t=…), sonst null. */
export function tokenFromHash(hash: string): string | null {
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const token = params.get("t");
  return token && /^[A-Za-z0-9_-]{20,128}$/.test(token) ? token : null;
}

/**
 * Gerät, auf dem die Seite gerade läuft - nur für die Vorauswahl im Assistenten. iPadOS meldet
 * sich als Mac, hat aber Touch: zählt als iPhone/iPad (Profil direkt installierbar).
 */
export function detectDevice(userAgent: string, maxTouchPoints = 0): CalDavDevice {
  if (/iPhone|iPad|iPod/i.test(userAgent)) return "iphone";
  if (/Macintosh|Mac OS X/i.test(userAgent)) return maxTouchPoints > 1 ? "iphone" : "mac";
  return "other";
}

/** Läuft die Seite selbst auf iPhone/iPad? Dann direkt «Profil laden» statt QR-Code. */
export function isAppleMobile(userAgent: string, maxTouchPoints = 0): boolean {
  return detectDevice(userAgent, maxTouchPoints) === "iphone";
}

export function fetchCalDavWritePolicy() {
  return browserApiFetch<{ write_policy: CalDavWritePolicy }>(CALDAV_API.writePolicy);
}

/**
 * Hat das Gerät mit dem aktuellen Passwort schon abgerufen? Nach «Neues Passwort» zählt ein früherer
 * Abruf nicht mehr - der Assistent wartet dann wieder auf das Gerät.
 */
export function fetchedSinceSecret(connection: Pick<CalDavConnection, "last_accessed_at" | "secret_created_at">): boolean {
  if (!connection.last_accessed_at) return false;
  return Date.parse(connection.last_accessed_at) >= Date.parse(connection.secret_created_at);
}
