import { Suspense } from "react";

import { AdminAnalytics } from "@/components/admin/admin-analytics";
import { requireAdminSession } from "@/lib/api/admin-server";

// Analysen (Admin-Redesign Phase D): Verläufe aus dem täglichen Kennzahlen-Rollup. Die Daten lädt
// die Client-Komponente je Tab und Zeitraum; Nutzung und Fehler nur für Owner (Backend prüft).
export default async function AdminAnalyticsPage() {
  const session = await requireAdminSession();

  return (
    <section className="admin-page">
      <Suspense>
        <AdminAnalytics permissions={session.admin?.permissions ?? []} />
      </Suspense>
    </section>
  );
}
