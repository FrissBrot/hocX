import { getTranslations } from "next-intl/server";

import { AdminDpa, type AdminDpaAcceptances, type AdminDpaVersion } from "@/components/admin/admin-dpa";
import { StatusBanner } from "@/components/ui/status-banner";
import { backendFetchWithSession } from "@/lib/api/server";

// Plattform-Admin › Rechtliches: Auftragsbearbeitungsvertrag (Versionen, Annahmen je Verein).
export default async function AdminLegalPage() {
  const t = await getTranslations("admin.dpa");
  const [versions, acceptances] = await Promise.all([
    backendFetchWithSession<AdminDpaVersion[]>("/api/admin/dpa/versions"),
    backendFetchWithSession<AdminDpaAcceptances>("/api/admin/dpa/acceptances"),
  ]);
  return (
    <section className="admin-page">
      {versions && acceptances ? <AdminDpa initialVersions={versions} initialAcceptances={acceptances} /> : <StatusBanner tone="error" message={t("loadFailed")} />}
    </section>
  );
}
