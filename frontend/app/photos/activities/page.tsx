import { redirect } from "next/navigation";

import { TimeMarkersView } from "@/components/photos/time-markers-view";
import { AppShell } from "@/components/ui/app-shell";
import { requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";

// Fotos › «Aktivitäten» (Zeitmarker, hocX 1.7): lesen mit photos.read, ändern mit time_markers.manage.
export default async function PhotoActivitiesPage() {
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
