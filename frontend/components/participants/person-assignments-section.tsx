import { getTranslations } from "next-intl/server";

import { ProfileAssignmentList } from "@/components/lists/profile-assignment-list";
import type { ProfileAssignment } from "@/types/api";

/** Abschnitt «Funktionen und Zuweisungen» (1.17, P3) der Personenseite, serverseitig gerendert und
 * als Slot an die Client-Komponente PersonPage gereicht (kein JS im Bundle von /participants/[id]). */
export async function PersonAssignmentsSection({ rows }: { rows: ProfileAssignment[] }) {
  const t = await getTranslations("contactDetails.assignments");
  return (
    <section className="card section-card person-card" aria-labelledby="person-assignments" data-testid="person-assignments">
      <div className="person-card-intro">
        <h2 id="person-assignments" className="person-section-title">{t("title")}</h2>
        <p className="person-card-description">{t("description")}</p>
      </div>
      <div className="person-card-body"><ProfileAssignmentList rows={rows} /></div>
    </section>
  );
}
