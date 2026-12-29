export const authFiles = {
  admin: "e2e/.auth/admin.json",
  writer: "e2e/.auth/writer.json",
  reader: "e2e/.auth/reader.json",
  tenantTwo: "e2e/.auth/admin-tenant-two.json",
  // Platform admin (PlatformAdmin, /api/admin/auth/*) - a completely separate login system
  // from the tenant AppUser sessions above: password + passkey only (AdminMfaService).
  platformAdmin: "e2e/.auth/platform-admin.json",
  // Zweiter Owner (1.20, Vier-Augen): gibt Anträge des Plattform-Admins frei. scripts/e2e.sh legt das
  // Konto über die Admin-CLI an (create-admin), das Passwort liegt in e2e/.auth (gitignored).
  platformApprover: "e2e/.auth/platform-approver.json",
};

export const platformApproverEmail = "platform-approver@hocx.local";
export const platformApproverPasswordFile = "e2e/.auth/platform-approver-password";
export const platformApproverPasskeyFile = "e2e/.auth/platform-approver-passkey.json";

// Software-Passkey des Plattform-Admins (soft-passkey.ts), damit ein späterer Lauf sich wieder anmeldet.
export const platformAdminPasskeyFile = "e2e/.auth/platform-admin-passkey.json";

// Eigener Software-Passkey je Spec, die Admin-Aktionen per Passkey bestätigt (auth.setup.ts legt sie
// als weitere Passkeys des Plattform-Admins an). Specs laufen parallel in mehreren Workern: teilten
// sie sich einen Passkey, verwendete ein Worker einen Signaturzähler, den ein anderer schon
// verbraucht hatte - das Backend sperrt den Passkey dann als möglichen Klon (admin_mfa_service.py,
// Review L8), und alle weiteren Bestätigungen scheitern mit passkey_not_registered.
// Innerhalb einer Datei laufen die Tests nacheinander (fullyParallel: false).
export const platformAdminSpecPasskeys = [
  "admin-passkey", "security-admin", "admin-backups", "storage-quota", "cloud-imports", "security-incidents", "backup-probe", "incident-actions",
  "claude-access", "recovery-kit", "privacy-breaches", "tenant-deletion",
  // 1.19 (B-08): Verifizierung und Nonprofit-Zulassung bestätigen/entziehen (tenant-verification)
  "nonprofit", "org-settings",
  // isolated-tenant.ts: je Spec-Datei mit eigenem Mandanten ein eigener Passkey
  "isolated-dashboard-widgets", "isolated-kasse", "isolated-permission-display", "isolated-setup-wizard", "isolated-storage-usage",
  // 1.19 P2/P4: Projekte (Feature projects nur im eigenen Mandanten)
  "isolated-projects",
  // 1.20 RBAC Phase 1: Admin-Konten je Rolle anlegen (admin-roles-120.spec.ts)
  "admin-roles",
] as const;
export type PlatformAdminSpecPasskey = (typeof platformAdminSpecPasskeys)[number];
export function platformAdminSpecPasskeyFile(spec: PlatformAdminSpecPasskey): string {
  return `e2e/.auth/platform-admin-passkey-${spec}.json`;
}

// Specs, die eine Vier-Augen-Aktion auslösen (four-eyes.ts): je Spec ein eigener Passkey des zweiten
// Owners (gleiches Problem mit Signaturzählern wie oben).
export const platformApproverSpecPasskeys = [
  "admin-passkey", "admin-backups", "tenant-deletion",
  "isolated-dashboard-widgets", "isolated-kasse", "isolated-permission-display", "isolated-setup-wizard", "isolated-storage-usage",
  "isolated-projects", "admin-roles",
] as const satisfies readonly PlatformAdminSpecPasskey[];
export type PlatformApproverSpecPasskey = (typeof platformApproverSpecPasskeys)[number];
export function platformApproverSpecPasskeyFile(spec: PlatformApproverSpecPasskey): string {
  return `e2e/.auth/platform-approver-passkey-${spec}.json`;
}

// TOTP-Secrets der Mandantenkonten aus auth.setup.ts (nur Laufzeit, e2e/.auth ist gitignored), damit
// eine Spec eine abgelaufene Bestätigung (step_up_required, 15 min) per TOTP erneuern kann.
export const tenantTotpFile = "e2e/.auth/tenant-totp.json";
