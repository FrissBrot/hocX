import { getTranslations } from "next-intl/server";

import { AdminClaudeAccess } from "@/components/admin/admin-claude-access";
import { StatusBanner } from "@/components/ui/status-banner";
import { backendFetchWithSession } from "@/lib/api/server";
import { CLAUDE_API } from "@/lib/claude-access/paths";
import type { AdminClaudeAccessOverview } from "@/lib/claude-access/types";
import type { AdminPlan } from "@/types/api";

// Plattform-Admin › Claude-Zugriff (1.8): Kennzahlen ohne Inhalte und ohne Objekt-IDs, Plan-Zuordnung
// des Features und globaler Notschalter. Der Systemcheck des Connector-Dienstes erscheint unter
// Systemstatus (admin.system.checks.*, Backend).
export default async function AdminClaudeAccessPage() {
  const t = await getTranslations("admin.claudeAccess");
  const [overview, plans] = await Promise.all([
    backendFetchWithSession<AdminClaudeAccessOverview>(CLAUDE_API.admin),
    backendFetchWithSession<AdminPlan[]>(CLAUDE_API.adminPlans),
  ]);
  return (
    <section className="admin-page">
      {overview ? <AdminClaudeAccess initialOverview={overview} plans={plans ?? []} /> : <StatusBanner tone="error" message={t("loadFailed")} />}
    </section>
  );
}
