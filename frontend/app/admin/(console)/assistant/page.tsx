import { getTranslations } from "next-intl/server";

import { AdminAssistant } from "@/components/admin/admin-assistant";
import { StatusBanner } from "@/components/ui/status-banner";
import { backendFetchWithSession } from "@/lib/api/server";
import { ASSISTANT_API, type AdminAssistantOverview } from "@/lib/assistant/api";

// Plattform-Konsole › Betrieb › Assistent (1.16): nur Owner (require_admin_owner im Backend).
// Verwaltung und Kennzahlen ohne Inhalte; in der Konsole läuft kein Assistent.
export default async function AdminAssistantPage() {
  const t = await getTranslations("admin.assistant");
  const overview = await backendFetchWithSession<AdminAssistantOverview>(ASSISTANT_API.admin);
  return (
    <section className="admin-page">
      {overview ? <AdminAssistant initialOverview={overview} /> : <StatusBanner tone="error" message={t("loadFailed")} />}
    </section>
  );
}
