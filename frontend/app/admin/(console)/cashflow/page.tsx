import { getTranslations } from "next-intl/server";

import { AdminCashflow } from "@/components/admin/admin-cashflow";
import { StatusBanner } from "@/components/ui/status-banner";
import { adminCanServer } from "@/lib/admin/tenant-detail-server";
import { backendFetchWithSession } from "@/lib/api/server";
import { CashflowOverview } from "@/types/api";

export default async function AdminCashflowPage() {
  const t = await getTranslations("adminCashflow");
  const [overview, allowed] = await Promise.all([backendFetchWithSession<CashflowOverview>("/api/admin/cashflow/overview"), adminCanServer("finance.billing.export")]);
  return (
    <>
      <section className="admin-page">
        {overview ? <AdminCashflow initialOverview={overview} canExport={allowed} /> : <StatusBanner tone="error" message={t("toast.loadFailed")} />}
      </section>
    </>
  );
}
