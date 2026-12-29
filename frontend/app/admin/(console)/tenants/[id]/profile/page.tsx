import { TenantSettingsPanel } from "@/components/admin/tenant-detail/tenant-detail-panels";
import { adminCanServer, loadAdminTenant } from "@/lib/admin/tenant-detail-server";

export default async function AdminTenantDetailTab({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [tenant, allowed] = await Promise.all([loadAdminTenant(id), adminCanServer("tenants.update")]);
  return <TenantSettingsPanel tenant={tenant} tab="stammdaten" readOnly={!allowed} />;
}
