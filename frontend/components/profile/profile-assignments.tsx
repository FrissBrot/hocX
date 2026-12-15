import { getTranslations } from "next-intl/server";

import { ProfileAssignmentList } from "@/components/lists/profile-assignment-list";
import { ProfileCard } from "@/components/profile/profile-blocks";
import { backendFetchWithSession } from "@/lib/api/server";
import type { ProfileAssignment } from "@/types/api";

/** «Mein Profil › Angaben»: eigene Funktionen und Zuweisungen aus Profil-Listen (1.17, P3), nur
 * lesend. Ohne Zuweisungen (auch früher keine) erscheint nichts. */
export async function ProfileAssignments() {
  const rows = await backendFetchWithSession<ProfileAssignment[]>("/api/users/me/assignments?history=true");
  if (!rows?.length) return null;
  const t = await getTranslations("contactDetails.assignments");
  return (
    <ProfileCard width="wide" title={t("title")} description={t("descriptionOwn")} className="person-assignments-card">
      <ProfileAssignmentList rows={rows} />
    </ProfileCard>
  );
}
