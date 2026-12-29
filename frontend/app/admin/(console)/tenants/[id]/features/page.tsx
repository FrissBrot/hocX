import { TenantFeaturesTab } from "@/components/admin/tenant-detail/tenant-extra-tabs";
import { adminCanServer, loadAdminTenant } from "@/lib/admin/tenant-detail-server";

// Features & Module (1.5.1): Stand je Katalog-Feature; Ändern bleibt unter «Abo & Abrechnung».
export default async function AdminTenantFeaturesTab({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [tenant, allowed] = await Promise.all([loadAdminTenant(id), adminCanServer("tenants.features.manage")]);
  return <TenantFeaturesTab tenantId={tenant.id} readOnly={!allowed} />;
}
