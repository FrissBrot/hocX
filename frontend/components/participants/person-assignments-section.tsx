import { getTranslations } from "next-intl/server";

import { ProfileAssignmentList } from "@/components/lists/profile-assignment-list";
import { PersonAssignmentsEditor } from "@/components/participants/person-assignments-editor";
import { PersonCard } from "@/components/participants/person-card";
import { ExtraIcon } from "@/components/participants/person-icons-extra";
import type { ProfileAssignment } from "@/types/api";

/** Karte «Funktionen und Zuweisungen» (1.17, P3) der Personenseite, serverseitig gerendert und
 * als Slot an die Client-Komponente PersonPage gereicht. Ohne Bearbeitungsrecht bleibt die
 * JS-freie Leseliste; mit `meetings.edit` (1.18, P10, `canEdit`) kommt die Pflege-Oberfläche
 * (Datum korrigieren, löschen, frühere Funktion nachtragen) als Client-Insel dazu. */
export async function PersonAssignmentsSection({ rows, canEdit = false, personId }: {
  rows: ProfileAssignment[];
  canEdit?: boolean;
  personId?: string;
}) {
  const t = await getTranslations("contactDetails.assignments");
  return (
    <PersonCard id="person-assignments" icon={<ExtraIcon name="badge" />} title={t("title")} testId="person-assignments">
      {canEdit && personId ? <PersonAssignmentsEditor personId={personId} rows={rows} /> : <ProfileAssignmentList rows={rows} />}
      <p className="pp-foot">{t("description")}</p>
    </PersonCard>
  );
}
