import {
  AdminNonprofitApplications,
  type AdminNonprofitApplication,
  type AdminNonprofitFollowup,
  type NonprofitCounts,
} from "@/components/admin/admin-nonprofit";
import { adminIsOwner } from "@/lib/admin/tenant-detail-server";
import { backendFetchWithSession } from "@/lib/api/server";

// hocX Nonprofit: Anträge prüfen (genehmigen = Zulassung + Verifizierung, ablehnen mit Begründung);
// «Zur Kenntnis»: Bestätigungen, abgelaufene Zulassungen, «nur lesen» nach Entzug
export default async function AdminNonprofitPage() {
  const [applications, counts, followup, isOwner] = await Promise.all([
    backendFetchWithSession<AdminNonprofitApplication[]>("/api/admin/nonprofit-applications?status=pending"),
    backendFetchWithSession<NonprofitCounts>("/api/admin/nonprofit-applications/counts"),
    backendFetchWithSession<AdminNonprofitFollowup>("/api/admin/nonprofit-followup"),
    adminIsOwner(),
  ]);

  return (
    <section className="panel">
      <AdminNonprofitApplications
        initialApplications={applications ?? []}
        initialCounts={counts ?? null}
        initialFollowup={followup ?? null}
        canDecide={isOwner}
      />
    </section>
  );
}
