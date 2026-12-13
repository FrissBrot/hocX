"use client";

import { useRouter } from "next/navigation";
import type { Route } from "next";
import { useTranslations } from "next-intl";

import { useMobileSession, useOpenMore } from "@/components/mobile/mobile-shell";
import { MobileIcon } from "@/components/mobile/mobile-icons";
import { MobileSubHeader } from "@/components/mobile/mobile-ui";
import { PhotosView } from "@/components/photos/photos-view";
import { can, featureAccess } from "@/lib/permissions";

/** Fotos: dieselbe Galerie wie am Desktop (Raster, Auswahl, Vollbild, Alben, Duplikate),
 * in der Mobile-Variante mit eigenem Kopf, Segment und Plus-Button. */
export function MobilePhotos() {
  const t = useTranslations("photos.view");
  const tMobile = useTranslations("mobile");
  const openMore = useOpenMore();
  const session = useMobileSession();
  const router = useRouter();
  return (
    <div className="mobile-page mobile-page-list mobile-photos">
      <MobileSubHeader
        title={t("pageTitle")}
        subtitle={t("description")}
        backLabel={tMobile("tabs.more")}
        onBack={openMore}
        actions={
          // Aktivitäten (Zeitmarker, 1.7): mobiler Einstieg, am Desktop der Knopf im Foto-Kopf
          <button type="button" className="mobile-icon-button" aria-label={t("activitiesLink")} onClick={() => router.push("/events/activities" as Route)}>
            <MobileIcon name="calendar" />
          </button>
        }
      />
      <div className="mobile-section mobile-embedded">
        <PhotosView
          mobile
          canManage={can(session, "photos.manage")}
          canShare={can(session, "sharing.public") && featureAccess(session, "photo_sharing") === "full"}
          canManageSettings={can(session, "settings.manage")}
          videoUploadsEnabled={session?.video_uploads_enabled === true}
        />
      </div>
    </div>
  );
}
