import { redirect } from "next/navigation";

import { TimeReportsView } from "@/components/time/time-reports-view";
import { TimeTabs } from "@/components/time/time-tabs";
import { AppShell } from "@/components/ui/app-shell";
import { FeatureNotice } from "@/components/ui/feature-notice";
import { requireSession } from "@/lib/api/server";
import { can, canAny, featureAccess } from "@/lib/permissions";

/** Zeit › Auswertung (1.19 P7, Brief 77): Summen, Balken je Woche, CSV (verschlüsselt) und Stundennachweis-PDF.
 * Jede Person sieht ihre eigene Zeit; fremde nur als Leitung (eigene Projekte) oder mit «Alle Zeiten ansehen». */
export default async function TimeReportsPage() {
  const session = await requireSession();
  const access = featureAccess(session, "time_tracking");
  if (!canAny(session, "time.track", "time.approve", "time.read_all")) redirect("/");
  const seesOthers = canAny(session, "time.approve", "time.read_all");
  return (
    <AppShell initialSession={session}>
      {access === "none" ? (
        <FeatureNotice feature="time_tracking" access={access} />
      ) : (
        <>
          {access === "read_only" ? <FeatureNotice feature="time_tracking" access={access} /> : null}
          <TimeTabs active="/time/reports" approvals={access === "full" && can(session, "time.approve")} reports />
          <TimeReportsView seesOthers={seesOthers} canExport={seesOthers} />
        </>
      )}
    </AppShell>
  );
}
