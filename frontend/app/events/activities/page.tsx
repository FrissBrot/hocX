import { redirect } from "next/navigation";

import { TimeMarkersView } from "@/components/photos/time-markers-view";
import { AppShell } from "@/components/ui/app-shell";
import { requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";

// Termine › «Aktivitäten» (Zeitmarker, hocX 1.7; seit 1.12 unter Termine, Design 53288f050355):
// lesen mit photos.read (wie GET /api/time-markers), ändern mit time_markers.manage.
export default async function EventActivitiesPage() {
  const session = await requireSession();
  if (!can(session, "photos.read")) redirect("/");
  return (
    <AppShell initialSession={session}>
      <section className="upload-history-shell">
        <TimeMarkersView canManage={can(session, "time_markers.manage")} canManageSources={can(session, "integrations.manage")} />
      </section>
    </AppShell>
  );
}
