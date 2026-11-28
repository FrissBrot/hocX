import { Suspense } from "react";

import { AdminJobStatus } from "@/components/admin/admin-job-status";
import { backendFetchWithSession } from "@/lib/api/server";
import { JobStatusOverview } from "@/types/api";

export default async function AdminJobsPage() {
  const overview = await backendFetchWithSession<JobStatusOverview>("/api/admin/jobs");

  return (
    <>
      <section className="panel">
        {/* Filter steht in der URL (useSearchParams) */}
        <Suspense fallback={null}>
          <AdminJobStatus initialOverview={overview ?? { items: [], generated_at: new Date().toISOString() }} />
        </Suspense>
      </section>
    </>
  );
}
