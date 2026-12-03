import { MobilePhotos } from "@/components/mobile/areas/mobile-misc";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { redirect } from "next/navigation";

import { PhotosView } from "@/components/photos/photos-view";
import { AppShell } from "@/components/ui/app-shell";
import { requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";

export default async function PhotosPage() {
  const session = await requireSession();
  const canView = can(session, "photos.read");

  if (!canView) {
    redirect("/");
  }

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={<MobilePhotos />}
        desktop={
          <>
          <section className="photos-page">
            <PhotosView
              canManage={can(session, "photos.manage")}
              canOpenTrash={can(session, "photos.manage") || can(session, "files.manage")}
              canImport={can(session, "files.import")}
              canShare={can(session, "sharing.public") && featureAccess(session, "photo_sharing") === "full"}
              canManageSettings={can(session, "settings.manage")}
              canShareWithTenants={can(session, "photos.manage") && featureAccess(session, "photo_sharing") === "full"}
              videoUploadsEnabled={session.video_uploads_enabled === true}
            />
          </section>
          </>
        }
      />
    </AppShell>
  );
}
