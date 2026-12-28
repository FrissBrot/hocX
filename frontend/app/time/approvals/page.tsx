import { redirect } from "next/navigation";

import { TimeApprovalsView } from "@/components/time/time-approvals-view";
import { TimeTabs } from "@/components/time/time-tabs";
import { AppShell } from "@/components/ui/app-shell";
import { FeatureNotice } from "@/components/ui/feature-notice";
import { requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";

/** Zeit › Freigaben (1.19 P7, Brief 75): eingereichte Zeit der eigenen Projekte freigeben oder zurückweisen.
 * Nur mit «Zeit freigeben»; welche Einträge die Person entscheiden darf, sagt das Backend je Eintrag. */
export default async function TimeApprovalsPage({ searchParams }: { searchParams: Promise<{ project?: string }> }) {
  const session = await requireSession();
  const access = featureAccess(session, "time_tracking");
  if (!can(session, "time.approve")) redirect("/time");
  const project = (await searchParams).project ?? null;
  return (
    <AppShell initialSession={session}>
      {access !== "full" ? (
        <FeatureNotice feature="time_tracking" access={access} />
      ) : (
        <>
          <TimeTabs active="/time/approvals" approvals reports />
          <TimeApprovalsView ownUserId={session.user?.id ?? null} initialProjectId={project && /^[0-9a-f-]{36}$/i.test(project) ? project : null} />
        </>
      )}
    </AppShell>
  );
}
