import { redirect } from "next/navigation";

import { FileImportView } from "@/components/file-import/file-import-view";
import { InboxSubjectSeen } from "@/components/notifications/inbox-subject-seen";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { parseImportSource, type CloudProvider, type ImportJob } from "@/lib/files/file-import";
import { can } from "@/lib/permissions";

export default async function FileImportPage({ searchParams }: { searchParams: Promise<{ source?: string; from?: string }> }) {
  const params = await searchParams;
  const session = await requireSession();
  if (!can(session, "files.import")) {
    redirect("/files");
  }
  const [jobs, providers] = await Promise.all([
    backendFetchWithSession<ImportJob[]>("/api/cloud-import/jobs"),
    backendFetchWithSession<CloudProvider[]>("/api/cloud-import/providers"),
  ]);
  return (
    <AppShell initialSession={session}>
      {/* Link aus einer Benachrichtigung (?job=<id>): Import-Ergebnis geöffnet */}
      <InboxSubjectSeen type="import_job" fromQuery="job" />
      <section className="file-import-shell">
        <FileImportView
          initialJobs={jobs ?? []}
          providers={providers ?? []}
          initialSource={parseImportSource(params.source)}
          backTo={params.from === "photos" ? "photos" : "files"}
        />
      </section>
    </AppShell>
  );
}
