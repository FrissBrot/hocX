import { Suspense } from "react";

import { SecurityEvents } from "@/components/admin/security/security-events";
import { adminCanServer } from "@/lib/admin/tenant-detail-server";

export default async function AdminSecurityEventsPage() {
  const allowed = await adminCanServer("security.blocks.manage");
  return (
    <section className="panel section-stack admin-security-panel">
      {/* useSearchParams (Filter in der URL) braucht eine Suspense-Grenze */}
      <Suspense fallback={null}>
        <SecurityEvents canWrite={allowed} />
      </Suspense>
    </section>
  );
}
