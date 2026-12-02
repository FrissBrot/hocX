import { redirect } from "next/navigation";

import { ResponsiveView } from "@/components/mobile/responsive-view";
import { SetupMobilePage } from "@/components/setup/setup-mobile-page";
import { SetupOverview } from "@/components/setup/setup-overview";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";
import { SETUP_PROFILE_HREF } from "@/lib/setup/setup-links";
import type { SetupState } from "@/types/api";
import "@/app/styles/setup-overview.css";

// Einstellungen › Einrichtung (1.11, Plan §4): alle Schritte des Vereins und die eigenen, das Team.
// Ohne settings.manage gibt es nur die persönlichen Schritte unter Mein Profil › Einrichtung.
export default async function TenantSetupPage() {
  const session = await requireSession();
  if (!can(session, "settings.manage")) {
    redirect(SETUP_PROFILE_HREF);
  }
  const state = await backendFetchWithSession<SetupState>("/api/setup").catch(() => null);
  const showTeam = can(session, "access.manage");
  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={<SetupMobilePage initialState={state} showTeam={showTeam} />}
        desktop={<SetupOverview initialState={state} showTeam={showTeam} />}
      />
    </AppShell>
  );
}
