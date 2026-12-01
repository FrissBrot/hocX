import { Suspense } from "react";

import { AdminJobStatus } from "@/components/admin/admin-job-status";
import { adminIsOwner } from "@/lib/admin/tenant-detail-server";
import { backendFetchWithSession } from "@/lib/api/server";
import { JobStatusOverview } from "@/types/api";

export default async function AdminJobsPage() {
  const [overview, isOwner] = await Promise.all([backendFetchWithSession<JobStatusOverview>("/api/admin/jobs"), adminIsOwner()]);

  return (
    <>
      <section className="panel">
        {/* Filter steht in der URL (useSearchParams) */}
        <Suspense fallback={null}>
          <AdminJobStatus initialOverview={overview ?? { items: [], generated_at: new Date().toISOString() }} canRun={isOwner} />
        </Suspense>
      </section>
    </>
  );
}
