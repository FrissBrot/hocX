import { TenantChargesPanel, TenantSettingsPanel } from "@/components/admin/tenant-detail/tenant-detail-panels";
import { adminCanServer, loadAdminTenant } from "@/lib/admin/tenant-detail-server";
import { backendFetchWithSession } from "@/lib/api/server";
import { TenantChargePage } from "@/types/api";

export default async function AdminTenantSubscriptionTab({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [tenant, allowed] = await Promise.all([loadAdminTenant(id), adminCanServer("tenants.subscription.manage")]);
  const charges = await backendFetchWithSession<TenantChargePage>(`/api/admin/cashflow/charges?tenant_id=${tenant.id}&limit=25&offset=0`);
  return (
    <>
      <TenantSettingsPanel tenant={tenant} tab="abo" readOnly={!allowed} />
      <TenantChargesPanel tenantId={tenant.id} initialPage={charges ?? { items: [], total: 0, totals: {} as TenantChargePage["totals"] }} />
    </>
  );
}
