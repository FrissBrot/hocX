import { notFound, redirect } from "next/navigation";

import { projectAccess } from "@/components/projects/access";
import { ProjectFile } from "@/components/projects/project-file";
import type { ProjectRead } from "@/components/projects/types";
import { AppShell } from "@/components/ui/app-shell";
import { FeatureNotice } from "@/components/ui/feature-notice";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can, featureAccess } from "@/lib/permissions";

import { loadProjectBasics } from "../load";

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Projektakte (1.19 P2/P4, Briefs 65/66/69/78). Fremde, unbekannte und nicht sichtbare Projekte: «nicht gefunden». */
export default async function ProjectPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const session = await requireSession();
  if (!can(session, "projects.read")) redirect("/");
  if (!UUID_PATTERN.test(id)) notFound();
  const [project, basics] = await Promise.all([
    backendFetchWithSession<ProjectRead>(`/api/projects/${encodeURIComponent(id)}`).catch(() => null),
    loadProjectBasics(session),
  ]);
  if (!project) notFound();
  const feature = featureAccess(session, "projects");
  return (
    <AppShell initialSession={session}>
      {feature === "read_only" ? <FeatureNotice feature="projects" access={feature} /> : null}
      <ProjectFile
        initialProject={project}
        access={projectAccess(session)}
        types={basics.types}
        people={basics.people}
        currency={session.current_tenant?.finance_currency ?? "CHF"}
        session={session}
      />
    </AppShell>
  );
}
