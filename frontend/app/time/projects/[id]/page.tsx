import { redirect } from "next/navigation";

import { ProjectTimePanel } from "@/components/time/project-time-panel";
import { AppShell } from "@/components/ui/app-shell";
import { FeatureNotice } from "@/components/ui/feature-notice";
import { requireSession } from "@/lib/api/server";
import { canAny, featureAccess } from "@/lib/permissions";

/** Zeit eines Projekts als eigene Seite (1.19 P7): derselbe Baustein wie der Reiter «Zeit» der Projektakte,
 * erreichbar aus dem Wochenblatt und für Links aus Benachrichtigungen. Das Backend filtert die Einträge. */
export default async function ProjectTimePage({ params }: { params: Promise<{ id: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "time_tracking");
  if (!canAny(session, "time.track", "time.approve", "time.read_all")) redirect("/");
  const { id } = await params;
  return (
    <AppShell initialSession={session}>
      {access === "none" ? (
        <FeatureNotice feature="time_tracking" access={access} />
      ) : (
        <section className="panel">
          <ProjectTimePanel projectId={id} session={session} showProjectTitle />
        </section>
      )}
    </AppShell>
  );
}
