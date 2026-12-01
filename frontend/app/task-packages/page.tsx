import { redirect } from "next/navigation";

import { TaskPackageManager } from "@/components/task-packages/task-package-manager";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { eligibleResponsibleList } from "@/lib/utils/responsible-lists";
import {
  CycleConfigSummary,
  ParticipantSummary,
  StructuredListDefinition,
  StructuredListEntry,
  TaskPackage,
  TaskPackageEventTag,
} from "@/types/api";
import { FeatureNotice } from "@/components/ui/feature-notice";
import { can, featureAccess } from "@/lib/permissions";

export default async function TaskPackagesPage() {
  const session = await requireSession();
  if (!can(session, "templates.manage")) {
    redirect("/");
  }
  const access = featureAccess(session, "task_packages");
  if (access === "none") {
    return (
      <AppShell initialSession={session}>
        <FeatureNotice feature="task_packages" access={access} />
      </AppShell>
    );
  }
  const [taskPackages, cycleConfigs, lists, participants, eventTags] = await Promise.all([
    backendFetchWithSession<TaskPackage[]>("/api/task-packages"),
    backendFetchWithSession<CycleConfigSummary[]>("/api/cycle-configs"),
    backendFetchWithSession<StructuredListDefinition[]>("/api/lists"),
    backendFetchWithSession<ParticipantSummary[]>("/api/participants?limit=500"),
    backendFetchWithSession<TaskPackageEventTag[]>("/api/task-packages/event-tags"),
  ]);
  // Nur Listen mit Text- und Personenspalte (z. B. Ämtlilisten) liefern Verantwortliche.
  const responsibleLists = (lists ?? []).filter((definition) => definition.is_active && eligibleResponsibleList(definition));
  const entriesByList = Object.fromEntries(
    await Promise.all(
      responsibleLists.map(async (definition) => [
        definition.id,
        (await backendFetchWithSession<StructuredListEntry[]>(`/api/lists/${definition.id}/entries`)) ?? [],
      ])
    )
  ) as Record<string, StructuredListEntry[]>;

  return (
    <AppShell initialSession={session}>
      {/* Seit 1.10 auch auf dem Smartphone (vorher nur Desktop-Hinweis): Tabellen scrollen quer */}
      <FeatureNotice feature="task_packages" access={access} />
      <section className="panel task-package-panel">
        <TaskPackageManager
          initialPackages={taskPackages ?? []}
          cycleConfigs={cycleConfigs ?? []}
          responsibleLists={responsibleLists}
          entriesByList={entriesByList}
          participants={participants ?? []}
          eventTags={eventTags ?? []}
          readOnly={access === "read_only"}
        />
      </section>
    </AppShell>
  );
}
