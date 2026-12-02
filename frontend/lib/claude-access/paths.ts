// Pfade und Feature-Code des Claude-Zugriffs, ohne Abhängigkeiten: auch aus Server-Komponenten
// importierbar (api.ts zieht Browser-Code nach). Angleichung an den API-Vertrag
// (audit-reports/plans/2026-11-29-claude-connector-api.md) nur hier und in types.ts.

/** Code des buchbaren Features (Entscheid 2, `downgrade: blocked`). */
export const CLAUDE_FEATURE_CODE = "claude_access";

export const CLAUDE_API = {
  me: "/api/claude-access/me",
  options: "/api/claude-access/me/options",
  preview: "/api/claude-access/me/preview",
  connections: "/api/claude-access/me/connections",
  connection: (id: string) => `/api/claude-access/me/connections/${encodeURIComponent(id)}`,
  /** 1.11: schlanker Zustand (Assistent wartet auf die Zustimmung in Claude) */
  status: (id: string) => `/api/claude-access/me/connections/${encodeURIComponent(id)}/status`,
  prepare: (id: string) => `/api/claude-access/me/connections/${encodeURIComponent(id)}/prepare`,
  revoke: (id: string) => `/api/claude-access/me/connections/${encodeURIComponent(id)}/revoke`,
  log: (id: string) => `/api/claude-access/me/connections/${encodeURIComponent(id)}/log`,
  /** Einzelauswahl von Fotos über die bestehende Galerie (Vertrag Abschnitt 2) */
  photoSearch: "/api/files",
  tenant: "/api/claude-access/tenant",
  /** GET nur ohne Suchbegriff */
  tenantUsers: "/api/claude-access/tenant/users",
  /** POST {q, offset, limit}: Suche nach Name/E-Mail im Body */
  tenantUsersSearch: "/api/claude-access/tenant/users/search",
  tenantUser: (userId: string) => `/api/claude-access/tenant/users/${encodeURIComponent(userId)}`,
  tenantConnections: "/api/claude-access/tenant/connections",
  tenantRevoke: (id: string) => `/api/claude-access/tenant/connections/${encodeURIComponent(id)}/revoke`,
  tenantLog: (id: string) => `/api/claude-access/tenant/connections/${encodeURIComponent(id)}/log`,
  consentInspect: "/api/claude-access/consent/inspect",
  consentApprove: "/api/claude-access/consent/approve",
  consentDeny: "/api/claude-access/consent/deny",
  admin: "/api/admin/claude-access",
  adminPlans: "/api/admin/plans",
} as const;

/** Erste Seite der Vereinslisten (Mitglieder, Verbindungen). */
export const CLAUDE_TENANT_PAGE_SIZE = 100;

/** Frontend-Route der Zustimmungsseite: OAuth «authorize» leitet mit #request=<id> hierher. */
export const CLAUDE_CONSENT_ROUTE = "/claude-connect";

/** Nur zur Benutzerführung (Backend prüft selbst): Feature im Abo gebucht. */
export function claudeFeatureEnabled(session: { current_tenant?: { enabled_features?: string[] | null } | null } | null | undefined): boolean {
  return Boolean(session?.current_tenant?.enabled_features?.includes(CLAUDE_FEATURE_CODE));
}
