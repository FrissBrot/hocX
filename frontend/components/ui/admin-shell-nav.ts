// Navigation des Plattform-Admins (Admin-Redesign, Plan §2): sieben Bereiche A–G als reine Daten,
// damit Sidebar, Brotkrumen und die Befehlspalette (Ctrl+K) dieselbe Quelle nutzen und die Logik
// ohne React testbar ist (Muster: app-shell-nav.ts).
//
// labelKey/titleKey sind Schlüssel im Namespace "adminShell" - übersetzt wird erst beim Rendern.
// permission: Recht (oder eines aus einer Liste), das die Seite zum Lesen braucht (Plattform-Katalog,
// RBAC Phase 1); ohne das Recht blendet die Navigation sie aus, statt eine 403-Seite zu zeigen.

import { adminCan, type PermissionRequirement } from "@/lib/admin/permissions";

export type AdminIconKey =
  | "dashboard" | "tenants" | "pricing" | "cashflow" | "users" | "domains" | "verifications" | "documents"
  | "errors" | "pipeline" | "jobs" | "system" | "notifications" | "admins" | "security" | "storage"
  | "backups" | "maintenance" | "analytics" | "settings" | "delivery" | "blocks" | "events" | "alerts"
  | "policy" | "audit" | "account" | "incidents" | "nonprofit";

/** Zähler aus GET /api/admin/nav-counts */
export type AdminNavCountKey = "tenants" | "verifications_open" | "nonprofit_open" | "nonprofit_followup" | "security_alerts" | "operations_problems" | "error_groups_open"
  | "package_requests_open" | "assistant_checks" | "approvals_open";
/** Status-Punkt eines Eintrags (Backups: läuft/Warnung/kritisch, sonst kein Punkt). */
export type AdminNavStatus = "running" | "warning" | "critical";
export type AdminNavCounts = Record<AdminNavCountKey, number | null> & { backup_status?: AdminNavStatus | null };

export type AdminNavLink = {
  href: string;
  labelKey: string;
  icon: AdminIconKey;
  badge?: AdminNavCountKey;
  /** Status-Punkt aus GET /api/admin/nav-counts (Feld backup_status) */
  status?: "backup_status";
  /** Recht zum Lesen der Seite (Benutzerführung; das Backend prüft selbst) */
  permission?: PermissionRequirement;
  /** zusätzliche Suchbegriffe für Ctrl+K (Schlüssel in adminShell.keywords.*) */
  keywordsKey?: string;
};

export type AdminNavGroup = {
  id: string;
  titleKey: string | null;
  badge?: AdminNavCountKey;
  links: AdminNavLink[];
};

const NAV: AdminNavGroup[] = [
  { id: "overview", titleKey: null, links: [{ href: "/admin", labelKey: "nav.dashboard", icon: "dashboard" }] },
  {
    id: "tenants",
    titleKey: "groups.tenants",
    links: [
      { href: "/admin/tenants", labelKey: "nav.tenants", permission: "tenants.list", icon: "tenants", badge: "tenants" },
      { href: "/admin/verifications", labelKey: "nav.verifications", permission: "tenants.verification.read", icon: "verifications", badge: "verifications_open" },
      { href: "/admin/nonprofit", labelKey: "nav.nonprofit", permission: "tenants.verification.read", icon: "nonprofit", badge: "nonprofit_open", keywordsKey: "keywords.nonprofit" },
      // 1.17 B2: Anfragen nach Assistent- und Speicherpaketen
      { href: "/admin/package-requests", labelKey: "nav.packageRequests", permission: "tenants.subscription.read", icon: "pricing", badge: "package_requests_open", keywordsKey: "keywords.packageRequests" },
      { href: "/admin/domains", labelKey: "nav.domains", permission: "tenants.domains.read", icon: "domains" },
      { href: "/admin/plans", labelKey: "nav.pricing", permission: "platform.catalog.read", icon: "pricing", keywordsKey: "keywords.pricing" },
      { href: "/admin/cashflow", labelKey: "nav.cashflow", permission: "finance.billing.read", icon: "cashflow", keywordsKey: "keywords.cashflow" },
    ],
  },
  {
    id: "access",
    titleKey: "groups.access",
    links: [
      { href: "/admin/users", labelKey: "nav.users", permission: "users.read", icon: "users" },
      { href: "/admin/admins", labelKey: "nav.admins", permission: "platform.admins.read", icon: "admins" },
      // 1.20 (RBAC Phase 1 RB3): Vier-Augen-Anträge freigeben, ablehnen, zurückziehen
      { href: "/admin/approvals", labelKey: "nav.approvals", permission: "platform.approvals.read", icon: "policy", badge: "approvals_open", keywordsKey: "keywords.approvals" },
    ],
  },
  {
    id: "security",
    titleKey: "groups.security",
    badge: "security_alerts",
    links: [
      { href: "/admin/security", labelKey: "nav.securityOverview", permission: ["security.dashboard.read", "platform.security_settings.read"], icon: "security" },
      { href: "/admin/security/incidents", labelKey: "nav.securityIncidents", permission: "security.incidents.read", icon: "incidents", badge: "security_alerts" },
      { href: "/admin/security/events", labelKey: "nav.securityEvents", permission: "security.events.read", icon: "events" },
      { href: "/admin/security/blocks", labelKey: "nav.securityBlocks", permission: "security.blocks.read", icon: "blocks" },
      { href: "/admin/security/alerts", labelKey: "nav.securityAlerts", permission: "security.events.read", icon: "alerts" },
      { href: "/admin/security/audit", labelKey: "nav.auditLog", permission: "security.audit.read", icon: "audit" },
      { href: "/admin/security/policy", labelKey: "nav.securityPolicy", permission: "security.dashboard.read", icon: "policy" },
    ],
  },
  {
    id: "operations",
    titleKey: "groups.operations",
    badge: "operations_problems",
    links: [
      { href: "/admin/system", labelKey: "nav.systemStatus", permission: "operations.status.read", icon: "system", badge: "operations_problems" },
      { href: "/admin/jobs", labelKey: "nav.jobs", permission: "operations.jobs.read", icon: "jobs" },
      { href: "/admin/error-logs", labelKey: "nav.errorLogs", permission: "operations.errors.read", icon: "errors", badge: "error_groups_open" },
      { href: "/admin/upload-pipeline", labelKey: "nav.uploadPipeline", permission: "operations.uploads.read", icon: "pipeline" },
      { href: "/admin/cloud-imports", labelKey: "nav.cloudImports", permission: "operations.cloud_imports.read", icon: "pipeline", keywordsKey: "keywords.cloudImports" },
      // 1.8: Claude-Zugriff (MCP-Connector) - Kennzahlen, Plan-Zuordnung, globaler Notschalter
      { href: "/admin/claude-access", labelKey: "nav.claudeAccess", permission: "platform.connector.read", icon: "system", keywordsKey: "keywords.claudeAccess" },
      // 1.16: KI-Assistent der Organisationen - Freigabe, Notschalter, Modelle, Kennzahlen ohne Inhalte
      { href: "/admin/assistant", labelKey: "nav.assistant", permission: "platform.settings.read", icon: "system", keywordsKey: "keywords.assistant" },
      { href: "/admin/operations/delivery", labelKey: "nav.delivery", permission: "platform.settings.read", icon: "delivery" },
      { href: "/admin/storage", labelKey: "nav.storage", permission: "storage.read", icon: "storage" },
      // 1.11: Speicher-Übersicht (verbraucht / Kapazität / verkauft, Verlauf, Hinweise)
      { href: "/admin/storage-usage", labelKey: "nav.storageUsage", permission: "storage.read", icon: "storage", keywordsKey: "keywords.storageUsage" },
      { href: "/admin/backups", labelKey: "nav.backups", permission: "backups.read", icon: "backups", status: "backup_status" },
      { href: "/admin/maintenance", labelKey: "nav.maintenance", permission: "operations.maintenance.read", icon: "maintenance" },
    ],
  },
  {
    id: "analytics",
    titleKey: "groups.analytics",
    links: [{ href: "/admin/analytics", labelKey: "nav.analytics", permission: "analytics.platform.read", icon: "analytics" }],
  },
  {
    id: "settings",
    titleKey: "groups.settings",
    links: [
      { href: "/admin/settings/notifications", labelKey: "nav.notifications", permission: "platform.settings.read", icon: "notifications", keywordsKey: "keywords.notifications" },
      { href: "/admin/document-templates", labelKey: "nav.documentTemplates", permission: "platform.templates.read", icon: "documents" },
      // 1.7: Auftragsbearbeitungsvertrag und Unterauftragsbearbeiter (Ändern verlangt owner)
      { href: "/admin/legal", labelKey: "nav.legal", permission: "platform.legal.read", icon: "policy", keywordsKey: "keywords.legal" },
      // 1.10: Verzeichnis der Datenschutzverletzungen (DSV Art. 15, DSGVO Art. 33 Abs. 5), nur owner
      { href: "/admin/privacy-breaches", labelKey: "nav.privacyBreaches", permission: "security.privacy_breaches.read", icon: "incidents", keywordsKey: "keywords.privacyBreaches" },
      // 1.5.1: read-only Einstellungsseiten
      { href: "/admin/settings/security", labelKey: "nav.settingsSecurity", permission: "platform.security_settings.read", icon: "policy", keywordsKey: "keywords.settingsSecurity" },
      { href: "/admin/settings/integrations", labelKey: "nav.settingsIntegrations", permission: "platform.settings.read", icon: "settings", keywordsKey: "keywords.settingsIntegrations" },
      { href: "/admin/settings/system", labelKey: "nav.settingsSystem", permission: "platform.settings.read", icon: "system", keywordsKey: "keywords.settingsSystem" },
    ],
  },
];

/** Seiten ausserhalb der Sidebar, die trotzdem Brotkrumen und einen Ctrl+K-Eintrag haben. */
export const ADMIN_EXTRA_LINKS: AdminNavLink[] = [
  { href: "/admin/account", labelKey: "nav.account", icon: "account", keywordsKey: "keywords.account" },
];

/** Navigation aus den Rechten der Person: Seiten ohne Leserecht ausgeblendet, leere Gruppen entfallen. */
export function buildAdminNav(permissions: readonly string[] | null | undefined): AdminNavGroup[] {
  return NAV.map((group) => ({ ...group, links: group.links.filter((link) => adminCan(permissions ?? [], link.permission)) })).filter(
    (group) => group.links.length > 0,
  );
}

function matches(href: string, pathname: string): boolean {
  return pathname === href || (href !== "/admin" && pathname.startsWith(`${href}/`));
}

/** Aktiver Eintrag = längster passender Pfad (/admin/security/events schlägt /admin/security). */
export function findActiveAdminLink(groups: AdminNavGroup[], pathname: string): { group: AdminNavGroup | null; link: AdminNavLink } | null {
  let best: { group: AdminNavGroup | null; link: AdminNavLink } | null = null;
  const candidates: Array<{ group: AdminNavGroup | null; link: AdminNavLink }> = [
    ...groups.flatMap((group) => group.links.map((link) => ({ group, link }))),
    ...ADMIN_EXTRA_LINKS.map((link) => ({ group: null, link })),
  ];
  for (const candidate of candidates) {
    if (matches(candidate.link.href, pathname) && (!best || candidate.link.href.length > best.link.href.length)) best = candidate;
  }
  return best;
}

export type AdminBreadcrumb = { groupTitleKey: string | null; link: AdminNavLink | null; /** Pfad liegt unter dem Eintrag (Detailseite) */ nested: boolean };

export function adminBreadcrumb(groups: AdminNavGroup[], pathname: string): AdminBreadcrumb {
  const active = findActiveAdminLink(groups, pathname);
  if (!active || active.link.href === "/admin") return { groupTitleKey: null, link: null, nested: false };
  return { groupTitleKey: active.group?.titleKey ?? null, link: active.link, nested: pathname !== active.link.href };
}

/** Zähler einer Gruppe: der Gruppen-Badge (falls gesetzt), sonst keiner. */
export function groupCount(group: AdminNavGroup, counts: AdminNavCounts | null): number | null {
  if (!group.badge || !counts) return null;
  const value = counts[group.badge];
  return typeof value === "number" && value > 0 ? value : null;
}

/** Zähler eines Eintrags; Mandanten zeigen auch 0 nicht (nur Gesamtzahl > 0), Warteschlangen nur > 0. */
export function linkCount(link: AdminNavLink, counts: AdminNavCounts | null): number | null {
  if (!link.badge || !counts) return null;
  const value = counts[link.badge];
  return typeof value === "number" && value > 0 ? value : null;
}

/** Status-Punkt eines Eintrags (null = kein Punkt, auch bei unbekanntem Wert). */
export function linkStatus(link: AdminNavLink, counts: AdminNavCounts | null): AdminNavStatus | null {
  if (!link.status || !counts) return null;
  const value = counts[link.status];
  return value === "running" || value === "warning" || value === "critical" ? value : null;
}

/** Zähler, die Aufmerksamkeit verlangen (Glocke in der Kopfleiste). */
export function attentionItems(counts: AdminNavCounts | null, permissions: readonly string[] | null | undefined): Array<{ key: AdminNavCountKey; count: number; href: string }> {
  if (!counts) return [];
  const items: Array<{ key: AdminNavCountKey; count: number; href: string }> = [];
  const push = (key: AdminNavCountKey, href: string) => {
    const value = counts[key];
    if (typeof value === "number" && value > 0) items.push({ key, count: value, href });
  };
  push("verifications_open", "/admin/verifications");
  push("nonprofit_open", "/admin/nonprofit");
  push("nonprofit_followup", "/admin/nonprofit");
  push("package_requests_open", "/admin/package-requests");
  push("approvals_open", "/admin/approvals");
  // Abgleich mit dem KI-Anbieter (nur Owner bekommt den Zähler)
  push("assistant_checks", "/admin/assistant?tab=billing");
  push("security_alerts", adminCan(permissions ?? [], "security.incidents.read") ? "/admin/security/incidents?status=new" : "/admin/security");
  push("operations_problems", adminCan(permissions ?? [], "operations.status.read") ? "/admin/system" : "/admin");
  return items;
}

// ── Einklappbare Bereiche (1.5.1, wie die Mandanten-Sidebar app-shell.tsx) ─────────────────
// Immer höchstens ein Bereich offen (Akkordeon), damit die Sidebar bei 1440×700 nicht scrollt.
// Die aktive Seite öffnet ihren Bereich automatisch; ohne aktiven Bereich (Übersicht, Profil) bleibt
// der zuletzt von Hand geöffnete offen (im Browser gemerkt, ADMIN_NAV_GROUP_KEY).

export const ADMIN_NAV_GROUP_KEY = "hocx-admin-nav-group";

/** Bereich der aktiven Seite (Gruppen ohne Titel, z. B. «Übersicht», sind nie einklappbar). */
export function activeAdminGroupId(groups: AdminNavGroup[], pathname: string): string | null {
  const active = findActiveAdminLink(groups, pathname);
  return active?.group && active.group.titleKey ? active.group.id : null;
}

/** Offener Bereich nach einer Navigation: aktiver Bereich, sonst der gemerkte (falls es ihn gibt). */
export function resolveOpenAdminGroup(groups: AdminNavGroup[], pathname: string, stored: string | null): string | null {
  const active = activeAdminGroupId(groups, pathname);
  if (active) return active;
  return stored && groups.some((group) => group.id === stored && group.titleKey) ? stored : null;
}

/** Klick auf einen Bereichskopf: öffnen (andere schliessen) oder den offenen schliessen. */
export function toggleAdminGroup(open: string | null, groupId: string): string | null {
  return open === groupId ? null : groupId;
}
