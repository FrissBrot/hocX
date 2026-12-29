import { getTranslations } from "next-intl/server";

import { AdminApprovals, type AdminApproval } from "@/components/admin/admin-approvals";
import { StatusBanner } from "@/components/ui/status-banner";
import { backendFetchWithSession } from "@/lib/api/server";

// Vier-Augen-Anträge (1.20, RBAC Phase 1 RB3). Lesen und entscheiden nur Owner (platform.approvals.*).
export default async function AdminApprovalsPage() {
  const t = await getTranslations("admin.approvals");
  const items = await backendFetchWithSession<AdminApproval[]>("/api/admin/approvals");
  return (
    <section className="panel">
      {items === null ? <StatusBanner tone="info" message={t("ownerOnly")} /> : <AdminApprovals initial={items} />}
    </section>
  );
}
