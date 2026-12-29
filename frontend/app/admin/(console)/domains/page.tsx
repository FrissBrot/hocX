import { Suspense } from "react";

import { AdminDomainOverview } from "@/components/admin/admin-domain-overview";
import { adminCanServer } from "@/lib/admin/tenant-detail-server";
import { backendFetchWithSession } from "@/lib/api/server";
import { AdminDomainPage } from "@/types/api";

export default async function AdminDomainsPage() {
  const [page, allowed] = await Promise.all([backendFetchWithSession<AdminDomainPage>("/api/admin/domains?limit=50&offset=0"), adminCanServer("tenants.domains.manage")]);

  return (
    <>
      <section className="panel">
        {/* Filter stehen in der URL (useServerTable liest useSearchParams) */}
        <Suspense fallback={null}>
          <AdminDomainOverview initialPage={page ?? { items: [], total: 0 }} canWrite={allowed} />
        </Suspense>
      </section>
    </>
  );
}
