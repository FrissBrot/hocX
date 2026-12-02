import { Suspense } from "react";
import { getTranslations } from "next-intl/server";

import { AdminStorageUsage } from "@/components/admin/admin-storage-usage";
import { StatusBanner } from "@/components/ui/status-banner";
import { requireAdminSession } from "@/lib/api/admin-server";
import { backendFetchWithSession } from "@/lib/api/server";
import type { PlatformStorageOverview } from "@/types/api";

// Speicher-Übersicht (1.11): verbraucht / Kapazität / verkauft, Verlauf und Hinweise aus der
// täglichen Messung (Job storage_usage_sample). Werte ändern darf nur owner (Backend prüft).
export default async function AdminStorageUsagePage() {
  const session = await requireAdminSession();
  const isOwner = session.admin?.role === "owner"; // rbac-ok: Plattform-Admin-Rolle (owner/support), nur Benutzerführung - Backend prüft require_admin_write
  const t = await getTranslations("admin.storageUsage");
  const overview = await backendFetchWithSession<PlatformStorageOverview>("/api/admin/storage/usage-overview");
  return (
    <section className="admin-page">
      {overview ? (
        <Suspense>
          <AdminStorageUsage initial={overview} isOwner={isOwner} />
        </Suspense>
      ) : (
        <StatusBanner tone="error" message={t("loadFailed")} />
      )}
    </section>
  );
}
