import { Suspense } from "react";

import { AdminDomainOverview } from "@/components/admin/admin-domain-overview";
import { adminIsOwner } from "@/lib/admin/tenant-detail-server";
import { backendFetchWithSession } from "@/lib/api/server";
import { AdminDomainPage } from "@/types/api";

export default async function AdminDomainsPage() {
  const [page, isOwner] = await Promise.all([backendFetchWithSession<AdminDomainPage>("/api/admin/domains?limit=50&offset=0"), adminIsOwner()]);

  return (
    <>
      <section className="panel">
        {/* Filter stehen in der URL (useServerTable liest useSearchParams) */}
        <Suspense fallback={null}>
          <AdminDomainOverview initialPage={page ?? { items: [], total: 0 }} canWrite={isOwner} />
        </Suspense>
      </section>
    </>
  );
}
