// GENERATED FILE - do not edit by hand. Source of truth: permissions/catalog.json (repo root).
// Regenerate with: python3 scripts/sync-permission-catalog.py

export type PermissionKey = "meetings.read" | "meetings.read_drafts" | "meetings.edit" | "meetings.approve" | "attendance.manage" | "todos.complete_own" | "todos.read_all" | "templates.edit" | "templates.manage" | "participants.read" | "participants.contacts" | "participants.manage" | "participants.contact_details" | "participants.export" | "finances.read" | "finances.manage" | "finances.close" | "expenses.submit" | "expenses.decide" | "fines.manage" | "partners.read" | "partners.manage" | "projects.read" | "projects.manage" | "time.track" | "time.approve" | "time.read_all" | "time.manage" | "billing.manage" | "reports.personal" | "files.read" | "files.manage" | "files.import" | "photos.read" | "photos.manage" | "time_markers.manage" | "sharing.public" | "submissions.read" | "submissions.review" | "submissions.manage" | "settings.manage" | "integrations.manage" | "activity.read" | "security.read" | "access.manage" | "reading_circles.manage" | "data.export" | "history.edit" | "assistant.use" | "assistant.data";
export type PermissionArea = "meetings" | "templates" | "participants" | "finances" | "projects" | "reports" | "files" | "submissions" | "administration";
export type PermissionFeature = "finance" | "abgabebox" | "custom_domain" | "verify_domain" | "task_packages" | "custom_roles" | "photo_sharing" | "document_designer" | "fines" | "todo_fines" | "accounting" | "projects" | "project_billing" | "time_tracking" | "business_partners" | "invoicing" | "claude_access" | "assistant";
export type SystemRoleKey = "admin" | "president" | "writer" | "kassier" | "reader";
export type PermissionScope = "all" | "assigned";

export type PermissionInfo = {
  key: PermissionKey;
  area: PermissionArea;
  feature: PermissionFeature | null;
  requiresMfa: boolean;
  implies: PermissionKey[];
  /** Mögliche Reichweiten ("all" zuerst = Standard); leer = Recht ohne Reichweite. */
  scopes: PermissionScope[];
};

export const PERMISSION_AREAS: readonly PermissionArea[] = ["meetings", "templates", "participants", "finances", "projects", "reports", "files", "submissions", "administration"];

export const PERMISSIONS: readonly PermissionInfo[] = [
  { key: "meetings.read", area: "meetings", feature: null, requiresMfa: false, implies: [], scopes: [] },
  { key: "meetings.read_drafts", area: "meetings", feature: null, requiresMfa: false, implies: ["meetings.read"], scopes: [] },
  { key: "meetings.edit", area: "meetings", feature: null, requiresMfa: false, implies: ["meetings.read_drafts"], scopes: [] },
  { key: "meetings.approve", area: "meetings", feature: null, requiresMfa: false, implies: ["meetings.read_drafts"], scopes: [] },
  { key: "attendance.manage", area: "meetings", feature: null, requiresMfa: false, implies: ["meetings.read"], scopes: [] },
  { key: "todos.complete_own", area: "meetings", feature: null, requiresMfa: false, implies: [], scopes: [] },
  { key: "todos.read_all", area: "meetings", feature: null, requiresMfa: false, implies: [], scopes: [] },
  { key: "templates.edit", area: "templates", feature: null, requiresMfa: false, implies: ["meetings.read"], scopes: [] },
  { key: "templates.manage", area: "templates", feature: null, requiresMfa: false, implies: ["templates.edit"], scopes: [] },
  { key: "participants.read", area: "participants", feature: null, requiresMfa: false, implies: [], scopes: [] },
  { key: "participants.contacts", area: "participants", feature: null, requiresMfa: false, implies: ["participants.read"], scopes: [] },
  { key: "participants.manage", area: "participants", feature: null, requiresMfa: false, implies: ["participants.contacts"], scopes: [] },
  { key: "participants.contact_details", area: "participants", feature: null, requiresMfa: true, implies: ["participants.read"], scopes: [] },
  { key: "participants.export", area: "participants", feature: null, requiresMfa: true, implies: ["participants.read"], scopes: [] },
  { key: "finances.read", area: "finances", feature: "finance", requiresMfa: false, implies: [], scopes: [] },
  { key: "finances.manage", area: "finances", feature: "finance", requiresMfa: false, implies: ["finances.read"], scopes: [] },
  { key: "finances.close", area: "finances", feature: "accounting", requiresMfa: true, implies: ["finances.read"], scopes: [] },
  { key: "expenses.submit", area: "finances", feature: "finance", requiresMfa: false, implies: [], scopes: [] },
  { key: "expenses.decide", area: "finances", feature: "finance", requiresMfa: false, implies: ["finances.read"], scopes: [] },
  { key: "fines.manage", area: "finances", feature: "fines", requiresMfa: false, implies: ["finances.read"], scopes: [] },
  { key: "partners.read", area: "finances", feature: "business_partners", requiresMfa: false, implies: [], scopes: [] },
  { key: "partners.manage", area: "finances", feature: "business_partners", requiresMfa: false, implies: ["partners.read"], scopes: [] },
  { key: "projects.read", area: "projects", feature: "projects", requiresMfa: false, implies: [], scopes: [] },
  { key: "projects.manage", area: "projects", feature: "projects", requiresMfa: false, implies: ["projects.read"], scopes: [] },
  { key: "time.track", area: "projects", feature: "time_tracking", requiresMfa: false, implies: ["projects.read"], scopes: [] },
  { key: "time.approve", area: "projects", feature: "time_tracking", requiresMfa: false, implies: ["projects.read"], scopes: [] },
  { key: "time.read_all", area: "projects", feature: "time_tracking", requiresMfa: true, implies: ["projects.read"], scopes: [] },
  { key: "time.manage", area: "projects", feature: "time_tracking", requiresMfa: true, implies: [], scopes: [] },
  { key: "billing.manage", area: "projects", feature: "project_billing", requiresMfa: false, implies: ["projects.read"], scopes: [] },
  { key: "reports.personal", area: "reports", feature: null, requiresMfa: false, implies: [], scopes: [] },
  { key: "files.read", area: "files", feature: null, requiresMfa: false, implies: [], scopes: [] },
  { key: "files.manage", area: "files", feature: null, requiresMfa: false, implies: ["files.read"], scopes: [] },
  { key: "files.import", area: "files", feature: null, requiresMfa: false, implies: [], scopes: [] },
  { key: "photos.read", area: "files", feature: null, requiresMfa: false, implies: [], scopes: [] },
  { key: "photos.manage", area: "files", feature: null, requiresMfa: false, implies: ["photos.read"], scopes: [] },
  { key: "time_markers.manage", area: "files", feature: null, requiresMfa: false, implies: ["photos.read"], scopes: [] },
  { key: "sharing.public", area: "files", feature: null, requiresMfa: false, implies: [], scopes: [] },
  { key: "submissions.read", area: "submissions", feature: "abgabebox", requiresMfa: false, implies: [], scopes: ["all", "assigned"] },
  { key: "submissions.review", area: "submissions", feature: "abgabebox", requiresMfa: false, implies: ["submissions.read"], scopes: ["all", "assigned"] },
  { key: "submissions.manage", area: "submissions", feature: "abgabebox", requiresMfa: false, implies: ["submissions.read"], scopes: [] },
  { key: "settings.manage", area: "administration", feature: null, requiresMfa: true, implies: [], scopes: [] },
  { key: "integrations.manage", area: "administration", feature: null, requiresMfa: true, implies: [], scopes: [] },
  { key: "activity.read", area: "administration", feature: null, requiresMfa: true, implies: [], scopes: [] },
  { key: "security.read", area: "administration", feature: null, requiresMfa: true, implies: [], scopes: [] },
  { key: "access.manage", area: "administration", feature: null, requiresMfa: true, implies: [], scopes: [] },
  { key: "reading_circles.manage", area: "administration", feature: null, requiresMfa: true, implies: [], scopes: [] },
  { key: "data.export", area: "administration", feature: null, requiresMfa: true, implies: [], scopes: [] },
  { key: "history.edit", area: "administration", feature: null, requiresMfa: true, implies: [], scopes: [] },
  { key: "assistant.use", area: "administration", feature: "assistant", requiresMfa: false, implies: [], scopes: [] },
  { key: "assistant.data", area: "administration", feature: "assistant", requiresMfa: false, implies: [], scopes: [] },
];

export const PERMISSION_KEYS: readonly PermissionKey[] = PERMISSIONS.map((permission) => permission.key);

export const SYSTEM_ROLE_KEYS: readonly SystemRoleKey[] = ["admin", "president", "writer", "kassier", "reader"];

export const SYSTEM_ROLE_PERMISSIONS: Readonly<Record<SystemRoleKey, readonly PermissionKey[]>> = {
  admin: PERMISSION_KEYS,
  president: ["meetings.read", "meetings.read_drafts", "meetings.approve", "todos.complete_own", "todos.read_all", "participants.read", "participants.contacts", "finances.read", "reports.personal", "files.read", "photos.read", "submissions.read", "assistant.use", "assistant.data", "attendance.manage", "partners.read", "projects.read", "projects.manage", "time.track", "time.approve", "time.read_all", "time.manage", "billing.manage", "expenses.submit"],
  writer: ["meetings.read", "meetings.read_drafts", "meetings.edit", "meetings.approve", "todos.complete_own", "templates.edit", "participants.read", "participants.contacts", "participants.manage", "finances.read", "reports.personal", "files.read", "files.manage", "photos.read", "photos.manage", "time_markers.manage", "sharing.public", "submissions.read", "submissions.review", "submissions.manage", "assistant.use", "assistant.data", "attendance.manage", "projects.read", "projects.manage", "time.track", "time.approve", "expenses.submit"],
  kassier: ["meetings.read", "meetings.read_drafts", "todos.complete_own", "finances.read", "finances.manage", "fines.manage", "reports.personal", "submissions.read", "assistant.use", "assistant.data", "partners.read", "partners.manage", "participants.read", "participants.contact_details", "projects.read", "billing.manage", "expenses.submit", "expenses.decide"],
  reader: ["meetings.read", "todos.complete_own", "assistant.use", "assistant.data", "projects.read", "expenses.submit"],
};

/** Klassifizierung (1.15): 0 öffentlich, 1 intern, 2 vertraulich, 3 streng vertraulich (nur Vault). */
export type ClassificationLevelKey = "public" | "internal" | "confidential" | "strictly_confidential";
export const CLASSIFICATION_LEVELS: readonly ClassificationLevelKey[] = ["public", "internal", "confidential", "strictly_confidential"];
export const CLASSIFICATION_DEFAULT = 1;
export const CLASSIFICATION_MAX_STORED = 2;
export const CLASSIFICATION_MFA_FROM = 2;
export const SYSTEM_ROLE_MAX_CLASSIFICATION: Readonly<Record<SystemRoleKey, number>> = {
  admin: 2,
  president: 2,
  writer: 1,
  kassier: 2,
  reader: 1,
};
