import { notFound, redirect } from "next/navigation";

import { TimeMarkerPhotosView } from "@/components/photos/time-marker-photos-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";
import type { TimeMarker } from "@/lib/photos/time-markers";

// Fotos einer Aktivität (Zeitmarker, hocX 1.7). Fremde und unbekannte IDs: 404 (Backend prüft den Mandanten).
export default async function PhotoActivityPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const session = await requireSession();
  if (!can(session, "photos.read")) redirect("/");
  if (!/^[0-9a-f-]{36}$/i.test(id)) notFound();
  const marker = await backendFetchWithSession<TimeMarker>(`/api/time-markers/${id}`);
  if (!marker) notFound();
  return (
    <AppShell initialSession={session}>
      <section className="upload-history-shell">
        <TimeMarkerPhotosView
          marker={marker}
          canManage={can(session, "photos.manage")}
          canShare={can(session, "sharing.public") && featureAccess(session, "photo_sharing") === "full"}
          canManageSettings={can(session, "settings.manage")}
        />
      </section>
    </AppShell>
  );
}
