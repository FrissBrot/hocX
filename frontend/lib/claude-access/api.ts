// Aufrufe des «Claude-Zugriffs» aus dem Browser. Pfade in ./paths.ts, Typen in ./types.ts; beides
// folgt dem API-Vertrag (audit-reports/plans/2026-11-29-claude-connector-api.md). Step-up
// (403 step_up_required beim Anlegen, Erweitern, Einschalten) erledigt browserApiFetch selbst.

import { browserApiFetch } from "@/lib/api/client";
import { stepUpFetch } from "@/lib/admin-step-up";
import { CLAUDE_API, CLAUDE_TENANT_PAGE_SIZE } from "@/lib/claude-access/paths";
import type {
  AdminClaudeAccessOverview,
  ClaudeAccessMe,
  ClaudeConnection,
  ClaudeConnectionConfig,
  ClaudeConnectionInput,
  ClaudeConnectionState,
  ClaudeConsentRequest,
  ClaudeConsentResult,
  ClaudeFilterOptions,
  ClaudeLogPage,
  ClaudePage,
  ClaudePhotoOption,
  ClaudePreview,
  ClaudeTenantConnection,
  ClaudeTenantSettings,
  ClaudeTenantSettingsInput,
  ClaudeTenantUser,
  ClaudeTenantUserSearch,
  ClaudeUserState,
} from "@/lib/claude-access/types";
import type { FileOverviewItem } from "@/types/api";

export { CLAUDE_API, CLAUDE_CONSENT_ROUTE, CLAUDE_FEATURE_CODE, claudeFeatureEnabled } from "@/lib/claude-access/paths";

const LOG_PAGE_SIZE = 50;

function logQuery(before: string | null): string {
  const params = new URLSearchParams({ limit: String(LOG_PAGE_SIZE) });
  if (before) params.set("before", before);
  return params.toString();
}

// --- Person ---------------------------------------------------------------------------------

export function fetchClaudeMe() {
  return browserApiFetch<ClaudeAccessMe>(CLAUDE_API.me);
}

export function fetchClaudeConnections() {
  return browserApiFetch<ClaudeConnection[]>(CLAUDE_API.connections);
}

export function fetchClaudeOptions() {
  return browserApiFetch<ClaudeFilterOptions>(CLAUDE_API.options);
}

/**
 * Einzelauswahl: Suche in der eigenen Galerie, nur Fotos. Seit 1.8 liefert only_images auch
 * Galerie-Videos; media_kind=image schliesst sie aus (Videos lehnt das Backend mit
 * claude_invalid_reference ab). Partner-Alben weist das Backend beim Speichern ab.
 */
export async function searchClaudePhotos(query: string): Promise<ClaudePhotoOption[]> {
  const params = new URLSearchParams({ only_images: "true", media_kind: "image", search: query, limit: "50" });
  const items = await browserApiFetch<FileOverviewItem[]>(`${CLAUDE_API.photoSearch}?${params.toString()}`);
  return (items ?? []).map((item) => ({ id: item.id, name: item.original_name, taken_at: item.group_date ?? null }));
}

/** Einzelauswahl Dateien: nur Dokumente (keine Fotos/Videos) aus der Dateiliste der App. */
export async function searchClaudeDocuments(query: string): Promise<ClaudePhotoOption[]> {
  const params = new URLSearchParams({ exclude_images: "true", search: query, limit: "50" });
  const items = await browserApiFetch<FileOverviewItem[]>(`${CLAUDE_API.photoSearch}?${params.toString()}`);
  return (items ?? []).map((item) => ({ id: item.id, name: item.original_name, taken_at: item.created_at ?? null }));
}

/** `countsOnly`: Live-Vorschau im Assistenten (nur Zahlen, ohne Beispielprotokoll, eigenes Rate-Limit). */
export function previewClaudeConfig(config: ClaudeConnectionConfig, { countsOnly = false }: { countsOnly?: boolean } = {}) {
  return browserApiFetch<ClaudePreview>(CLAUDE_API.preview, {
    method: "POST",
    body: JSON.stringify(countsOnly ? { config, counts_only: true } : { config }),
  });
}

/** Zustand einer eigenen Verbindung (Polling im Schritt «In Claude verbinden»). */
export function fetchClaudeConnectionStatus(id: string) {
  return browserApiFetch<ClaudeConnectionState>(CLAUDE_API.status(id));
}

/** `stepUpDescription`: Erklärung im Bestätigungsdialog, falls das Backend eine frische Anmeldung verlangt. */
export function createClaudeConnection(input: ClaudeConnectionInput, stepUpDescription?: string) {
  return browserApiFetch<ClaudeConnection>(CLAUDE_API.connections, {
    method: "POST",
    body: JSON.stringify({ ...input, acknowledged: true }),
    stepUpDescription,
  });
}

export function updateClaudeConnection(id: string, input: Partial<ClaudeConnectionInput>, stepUpDescription?: string) {
  return browserApiFetch<ClaudeConnection>(CLAUDE_API.connection(id), { method: "PATCH", body: JSON.stringify(input), stepUpDescription });
}

/** Erneut verbindbar machen (30 Minuten), z. B. nach Passwortwechsel oder abgelaufenem Zeitfenster. */
export function prepareClaudeConnection(id: string, stepUpDescription?: string) {
  return browserApiFetch<ClaudeConnection>(CLAUDE_API.prepare(id), { method: "POST", stepUpDescription });
}

export function revokeClaudeConnection(id: string) {
  return browserApiFetch<ClaudeConnection>(CLAUDE_API.revoke(id), { method: "POST" });
}

export function fetchClaudeLog(id: string, before: string | null) {
  return browserApiFetch<ClaudeLogPage>(`${CLAUDE_API.log(id)}?${logQuery(before)}`);
}

// --- Verein ---------------------------------------------------------------------------------

export function saveClaudeTenantSettings(input: ClaudeTenantSettingsInput) {
  return browserApiFetch<ClaudeTenantSettings>(CLAUDE_API.tenant, { method: "PUT", body: JSON.stringify(input) });
}

/**
 * Mitgliederliste des Vereins. Mit Suchbegriff über POST /tenant/users/search (Name/E-Mail nur im
 * Body, nie in URL oder Logs), ohne Suchbegriff über GET /tenant/users.
 */
export function fetchClaudeTenantUsers(query: string) {
  const q = query.trim();
  if (q) {
    const body: ClaudeTenantUserSearch = { q, offset: 0, limit: CLAUDE_TENANT_PAGE_SIZE };
    return browserApiFetch<ClaudePage<ClaudeTenantUser>>(CLAUDE_API.tenantUsersSearch, { method: "POST", body: JSON.stringify(body) });
  }
  const params = new URLSearchParams({ offset: "0", limit: String(CLAUDE_TENANT_PAGE_SIZE) });
  return browserApiFetch<ClaudePage<ClaudeTenantUser>>(`${CLAUDE_API.tenantUsers}?${params.toString()}`);
}

export function setClaudeTenantUserState(userId: string, state: ClaudeUserState) {
  return browserApiFetch<ClaudeTenantUser>(CLAUDE_API.tenantUser(userId), { method: "PUT", body: JSON.stringify({ state }) });
}

export function revokeClaudeTenantConnection(id: string) {
  return browserApiFetch<ClaudeTenantConnection>(CLAUDE_API.tenantRevoke(id), { method: "POST" });
}

export function fetchClaudeTenantLog(id: string, before: string | null) {
  return browserApiFetch<ClaudeLogPage>(`${CLAUDE_API.tenantLog(id)}?${logQuery(before)}`);
}

// --- Zustimmung (OAuth) ---------------------------------------------------------------------

export function inspectClaudeConsent(requestId: string) {
  return browserApiFetch<ClaudeConsentRequest>(CLAUDE_API.consentInspect, { method: "POST", body: JSON.stringify({ request_id: requestId }) });
}

export function approveClaudeConsent(requestId: string, connectionId: string, stepUpDescription?: string) {
  return browserApiFetch<ClaudeConsentResult>(CLAUDE_API.consentApprove, {
    method: "POST",
    body: JSON.stringify({ request_id: requestId, connection_id: connectionId }),
    stepUpDescription,
  });
}

export function denyClaudeConsent(requestId: string) {
  return browserApiFetch<ClaudeConsentResult>(CLAUDE_API.consentDeny, { method: "POST", body: JSON.stringify({ request_id: requestId }) });
}

// --- Plattform-Admin ------------------------------------------------------------------------

/** Globaler Notschalter; Passkey-Bestätigung wie die übrigen Plattform-Einstellungen. */
export function setAdminClaudeAccessEnabled(enabled: boolean) {
  return stepUpFetch<AdminClaudeAccessOverview>("platform-settings", CLAUDE_API.admin, {
    method: "PUT",
    body: JSON.stringify({ enabled }),
  });
}
