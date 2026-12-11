import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { ReadingCircleManagement } from "@/components/reading-circles/reading-circle-management";
import { AppShell } from "@/components/ui/app-shell";
import { RouteTabs } from "@/components/ui/route-tabs";
import { userAreaTabs } from "@/components/ui/section-tabs";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";
import type { CircleRead, ParticipantSummary, RoleRead } from "@/types/api";

/** Zugriff › Lesekreise (1.15, K2): Kreise aus Rollen und Personen, die abgeschlossene Protokolle lesen. */
export default async function ReadingCirclesPage() {
  const session = await requireSession();
  if (!can(session, "reading_circles.manage")) {
    redirect("/");
  }
  const t = await getTranslations("nav");
  const canListRoles = can(session, "access.manage");
  const [circles, roles, people] = await Promise.all([
    backendFetchWithSession<CircleRead[]>("/api/reading-circles?include_archived=true"),
    // Rollenliste nur mit access.manage (GET /api/roles); sonst bleiben gespeicherte Rollen erhalten
    canListRoles ? backendFetchWithSession<RoleRead[]>("/api/roles") : Promise.resolve(null),
    can(session, "participants.read") ? backendFetchWithSession<ParticipantSummary[]>("/api/participants?limit=2000") : Promise.resolve(null),
  ]);

  return (
    <AppShell initialSession={session}>
      <RouteTabs
        tabs={userAreaTabs(t, { access: canListRoles, readingCircles: true })}
        activeHref="/users/reading-circles"
      />
      <section className="panel">
        <ReadingCircleManagement
          initialCircles={circles ?? []}
          roles={roles}
          people={(people ?? []).map((person) => ({ id: person.id, display_name: person.display_name }))}
        />
      </section>
    </AppShell>
  );
}
