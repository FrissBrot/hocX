import { redirect } from "next/navigation";

import { projectAccess } from "@/components/projects/access";
import { ProjectsView } from "@/components/projects/projects-view";
import { AppShell } from "@/components/ui/app-shell";
import { FeatureNotice } from "@/components/ui/feature-notice";
import { requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";

import { loadProjectBasics } from "./load";

/** Projekte bzw. «Anlässe» (1.19 P2, Brief 63). Ohne Feature nur der Hinweis «Im Abo nicht enthalten» (direkter Aufruf). */
export default async function ProjectsPage() {
  const session = await requireSession();
  const feature = featureAccess(session, "projects");
  if (feature === "none") {
    if (!session.permissions?.includes("projects.read")) redirect("/");
    return (
      <AppShell initialSession={session}>
        <FeatureNotice feature="projects" access={feature} />
      </AppShell>
    );
  }
  if (!can(session, "projects.read")) redirect("/");
  const { types, people } = await loadProjectBasics(session);
  const access = projectAccess(session);
  return (
    <AppShell initialSession={session}>
      {feature === "read_only" ? <FeatureNotice feature="projects" access={feature} /> : null}
      <ProjectsView
        access={access}
        types={types}
        people={people}
        ownUserId={session.user?.id ?? null}
        canSuggestFromBudgets={access.manage && access.accounting && access.meetingsEdit}
      />
    </AppShell>
  );
}
