import { adminCan } from "@/lib/admin/permissions";
import { Suspense } from "react";

import { AdminAnalytics } from "@/components/admin/admin-analytics";
import { requireAdminSession } from "@/lib/api/admin-server";

// Analysen (Admin-Redesign Phase D): Verläufe aus dem täglichen Kennzahlen-Rollup. Die Daten lädt
// die Client-Komponente je Tab und Zeitraum; Nutzung und Fehler nur für Owner (Backend prüft).
export default async function AdminAnalyticsPage() {
  const session = await requireAdminSession();
  // Nutzung je Organisation und Fehler-Auswertung nur mit Recht (Benutzerführung; das Backend prüft selbst)
  const isOwner = adminCan(session, "analytics.tenant.read") && adminCan(session, "operations.errors.read");
  return (
    <section className="admin-page">
      <Suspense>
        <AdminAnalytics isOwner={isOwner} />
      </Suspense>
    </section>
  );
}
