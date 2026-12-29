import { cache } from "react";
import { notFound } from "next/navigation";

import { requireAdminSession } from "@/lib/api/admin-server";
import { backendFetchWithSession } from "@/lib/api/server";
import { adminCan, type PermissionRequirement } from "@/lib/admin/permissions";
import { AdminTenantSummary } from "@/types/api";

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Mandant der Detailseite /admin/tenants/[id] - einmal pro Render (Layout und Tab teilen den Abruf). */
export const loadAdminTenant = cache(async function loadAdminTenant(id: string): Promise<AdminTenantSummary> {
  if (!UUID_PATTERN.test(id)) notFound();
  const tenant = await backendFetchWithSession<AdminTenantSummary>(`/api/admin/tenants/${id}`);
  if (tenant === null) notFound();
  return tenant;
});

/** Recht der angemeldeten Plattform-Admin-Person (1.20, RBAC Phase 1) - nur Benutzerführung, das Backend
 * prüft jede Route selbst. ``requirement``: ein Recht oder eines aus einer Liste. */
export async function adminCanServer(requirement: PermissionRequirement): Promise<boolean> {
  return adminCan(await requireAdminSession(), requirement);
}
