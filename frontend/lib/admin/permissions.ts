// Rechte der Plattform-Admins (1.20, RBAC Phase 1 RB2). Quelle ist das Backend
// (core/platform_admin_catalog.py, Sitzung GET /api/admin/auth/session: roles, permissions); hier nur
// Benutzerführung - jede Route prüft ihr Recht selbst (admin_security.require_platform_route_permission).

import type { AdminSessionInfo } from "@/types/api";

export const PLATFORM_ROLES = ["owner", "technical", "customer_support", "billing", "readonly"] as const;
export type PlatformRole = (typeof PLATFORM_ROLES)[number];

/** Recht oder eines aus einer Liste (any). */
export type PermissionRequirement = string | readonly string[];

type PermissionSource = AdminSessionInfo | readonly string[] | null | undefined;

function permissionsOf(source: PermissionSource): readonly string[] {
  if (!source) return [];
  if (Array.isArray(source)) return source as readonly string[];
  return (source as AdminSessionInfo).admin?.permissions ?? [];
}

export function adminCan(source: PermissionSource, requirement: PermissionRequirement | undefined): boolean {
  if (!requirement) return true;
  const granted = permissionsOf(source);
  return typeof requirement === "string" ? granted.includes(requirement) : requirement.some((item) => granted.includes(item));
}

/** Mächtigste Rolle in fester Reihenfolge (Anzeige). */
export function primaryRole(roles: readonly string[] | null | undefined): PlatformRole | null {
  return PLATFORM_ROLES.find((role) => roles?.includes(role)) ?? null;
}

/** Nur lesend: ohne jedes Schreibrecht (Hinweisbanner der Konsole). */
export function isReadOnlyAdmin(source: PermissionSource): boolean {
  const granted = permissionsOf(source);
  return granted.length > 0 && granted.every((permission) => /\.(read|list|search|export)$/.test(permission));
}
