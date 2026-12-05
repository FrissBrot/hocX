import { AdminTenantVerificationPanel } from "@/components/admin/admin-identity-verification";
import { AdminTenantNonprofitPanel } from "@/components/admin/admin-nonprofit";
import { adminIsOwner, loadAdminTenant } from "@/lib/admin/tenant-detail-server";

export default async function AdminTenantVerificationTab({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [tenant, isOwner] = await Promise.all([loadAdminTenant(id), adminIsOwner()]);
  return (
    <section className="panel admin-tenant-detail-panel">
      <AdminTenantVerificationPanel tenantId={tenant.id} tenantName={tenant.name} />
      {/* hocX Nonprofit: Zulassung setzt eine gültige Verifizierung voraus, deshalb im selben Tab */}
      <AdminTenantNonprofitPanel tenantId={tenant.id} tenantName={tenant.name} canDecide={isOwner} />
    </section>
  );
}
