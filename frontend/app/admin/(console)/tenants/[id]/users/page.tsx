import { notFound } from "next/navigation";

import { TenantSettingsPanel } from "@/components/admin/tenant-detail/tenant-detail-panels";
import { adminCanServer, loadAdminTenant } from "@/lib/admin/tenant-detail-server";

// Benutzerliste ist require_admin_owner und auditiert (admin.tenant_users_viewed) - nur owner.
export default async function AdminTenantUsersTab({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [tenant, allowed] = await Promise.all([loadAdminTenant(id), adminCanServer("tenants.users.read")]);
  if (!allowed) notFound();
  return <TenantSettingsPanel tenant={tenant} tab="benutzer" readOnly={false} />;
}
