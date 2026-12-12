import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { ReadingCircleManagement } from "@/components/reading-circles/reading-circle-management";
import { AppShell } from "@/components/ui/app-shell";
import { RouteTabs } from "@/components/ui/route-tabs";
import { userAreaTabs } from "@/components/ui/section-tabs";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";
import type { CircleMemberOptions, CircleRead, StructuredListDefinition } from "@/types/api";

/** Zugriff › Lesekreise (1.15, K2): Kreise aus Rollen und Personen, die abgeschlossene Protokolle lesen. */
export default async function ReadingCirclesPage() {
  const session = await requireSession();
  if (!can(session, "reading_circles.manage")) {
    redirect("/");
  }
  const t = await getTranslations("nav");
  const canListRoles = can(session, "access.manage");
  // Auswahl für Mitglieder (nur Namen) - eigener Endpunkt, damit die Verwaltung der Kreise weder
  // «Benutzer & Rollen verwalten» noch die Personenliste braucht
  // Listen für «Mitglieder aus Liste» (1.16): GET /api/lists verlangt «Sitzungen bearbeiten»
  const canListLists = can(session, "meetings.edit");
  const [circles, options, lists] = await Promise.all([
    backendFetchWithSession<CircleRead[]>("/api/reading-circles?include_archived=true"),
    backendFetchWithSession<CircleMemberOptions>("/api/reading-circles/member-options"),
    canListLists ? backendFetchWithSession<StructuredListDefinition[]>("/api/lists") : Promise.resolve(null),
  ]);

  return (
    <AppShell initialSession={session}>
      <RouteTabs
        tabs={userAreaTabs(t, canListRoles, true)}
        activeHref="/users/reading-circles"
      />
      <section className="panel">
        <ReadingCircleManagement
          initialCircles={circles ?? []}
          roles={options?.roles ?? null}
          people={options?.people ?? []}
          lists={canListLists ? (lists ?? []) : null}
        />
      </section>
    </AppShell>
  );
}
