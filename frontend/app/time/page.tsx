import { redirect } from "next/navigation";

import { MyTimeView } from "@/components/time/my-time-view";
import { TimeTabs } from "@/components/time/time-tabs";
import { AppShell } from "@/components/ui/app-shell";
import { FeatureNotice } from "@/components/ui/feature-notice";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, canAny, featureAccess } from "@/lib/permissions";
import type { ParticipantSummary } from "@/types/api";

/** Übersicht › Meine Zeit (1.19 P7, Briefs 72/73): Wochenblatt am Computer, Tagesrapport am Handy. Ohne gebuchte
 * Zeiterfassung nur der Hinweis «Im Abo nicht enthalten» (nur bei direktem Aufruf). Das Backend prüft jede Abfrage. */
export default async function TimePage({ searchParams }: { searchParams: Promise<{ project?: string }> }) {
  const session = await requireSession();
  // Link «Zeit eines Projekts» (z. B. Platzhalter im Reiter «Zeit» der Projektakte): eigene Projektseite
  const project = (await searchParams).project;
  if (project && /^[0-9a-f-]{36}$/i.test(project)) redirect(`/time/projects/${project}`);
  const access = featureAccess(session, "time_tracking");
  if (!canAny(session, "time.track", "time.approve", "time.read_all", "time.manage")) redirect("/");
  if (access === "none") {
    return (
      <AppShell initialSession={session}>
        <FeatureNotice feature="time_tracking" access={access} />
      </AppShell>
    );
  }
  // Erfassen für Personen ohne Login: nur Projektleitungen («Zeit freigeben»), das Backend prüft je Projekt
  const proxy = access === "full" && can(session, "time.approve") && can(session, "participants.read")
    ? ((await backendFetchWithSession<ParticipantSummary[]>("/api/participants?active_only=true&limit=2000").catch(() => null)) ?? [])
        .filter((person) => person.login_enabled === false && person.is_active && !person.left_at)
        .map((person) => ({ id: person.id, name: person.display_name }))
    : [];
  return (
    <AppShell initialSession={session}>
      {access === "read_only" ? <FeatureNotice feature="time_tracking" access={access} /> : null}
      <TimeTabs active="/time" approvals={access === "full" && can(session, "time.approve")} reports />
      <MyTimeView ownUserId={session.user?.id ?? null} canTrack={access === "full" && can(session, "time.track")} proxyPeople={proxy} />
    </AppShell>
  );
}
