import { getTranslations } from "next-intl/server";

import { ProfileAssignmentList } from "@/components/lists/profile-assignment-list";
import { PersonCard } from "@/components/participants/person-card";
import { ExtraIcon } from "@/components/participants/person-icons-extra";
import type { ProfileAssignment } from "@/types/api";

/** Karte «Funktionen und Zuweisungen» (1.17, P3) der Personenseite, serverseitig gerendert und
 * als Slot an die Client-Komponente PersonPage gereicht (kein JS im Bundle von /participants/[id]). */
export async function PersonAssignmentsSection({ rows }: { rows: ProfileAssignment[] }) {
  const t = await getTranslations("contactDetails.assignments");
  return (
    <PersonCard id="person-assignments" icon={<ExtraIcon name="badge" />} title={t("title")} testId="person-assignments">
      <ProfileAssignmentList rows={rows} />
      <p className="pp-foot">{t("description")}</p>
    </PersonCard>
  );
}
