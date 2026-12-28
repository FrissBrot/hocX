import { redirect } from "next/navigation";

import { ProjectTypesSettings } from "@/components/projects/project-types-settings";
import type { ProjectTypeRead } from "@/components/projects/types";
import { AppShell } from "@/components/ui/app-shell";
import { FeatureNotice } from "@/components/ui/feature-notice";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";

/** Einstellungen › Projektarten (1.19 P2, Brief 68). Verwalten mit «Projekte verwalten» (Backend prüft jede Änderung). */
export default async function ProjectTypesPage() {
  const session = await requireSession();
  if (!can(session, "projects.manage")) redirect("/");
  const feature = featureAccess(session, "projects");
  const types = (await backendFetchWithSession<ProjectTypeRead[]>("/api/project-types?include_archived=true").catch(() => null)) ?? [];
  return (
    <AppShell initialSession={session}>
      {feature !== "full" ? <FeatureNotice feature="projects" access={feature} /> : null}
      <ProjectTypesSettings initialTypes={types} timeBooked={featureAccess(session, "time_tracking") === "full"} canManage={feature === "full"} />
    </AppShell>
  );
}
