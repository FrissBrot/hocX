import { AdminNonprofitApplications, type AdminNonprofitApplication, type NonprofitCounts } from "@/components/admin/admin-nonprofit";
import { adminIsOwner } from "@/lib/admin/tenant-detail-server";
import { backendFetchWithSession } from "@/lib/api/server";

// hocX Nonprofit: Anträge prüfen (genehmigen = Zulassung + Verifizierung, ablehnen mit Begründung)
export default async function AdminNonprofitPage() {
  const [applications, counts, isOwner] = await Promise.all([
    backendFetchWithSession<AdminNonprofitApplication[]>("/api/admin/nonprofit-applications?status=pending"),
    backendFetchWithSession<NonprofitCounts>("/api/admin/nonprofit-applications/counts"),
    adminIsOwner(),
  ]);

  return (
    <section className="panel">
      <AdminNonprofitApplications initialApplications={applications ?? []} initialCounts={counts ?? null} canDecide={isOwner} />
    </section>
  );
}
