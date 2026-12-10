import { MobileProtocols } from "@/components/mobile/areas/mobile-protocols";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { AppShell } from "@/components/ui/app-shell";
import { ProtocolBuilder } from "@/components/protocol/protocol-builder";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { ProtocolSummary, TemplateSummary } from "@/types/api";
import { can } from "@/lib/permissions";

export default async function ProtocolsPage() {
  const session = await requireSession();
  const canWrite = can(session, "meetings.edit");
  // Zurückstufen eines abgeschlossenen (= freigegebenen) Protokolls verlangt meetings.approve.
  // Abgeschlossene Protokolle wiedereröffnen: meetings.approve und (1.13) «Abgeschlossene Daten ändern»
  const canReopen = can(session, "meetings.approve") && can(session, "history.edit");

  const [items, templates, preference] = await Promise.all([
    backendFetchWithSession<ProtocolSummary[]>("/api/protocols"),
    canWrite ? backendFetchWithSession<TemplateSummary[]>("/api/templates") : Promise.resolve([]),
    canWrite ? backendFetchWithSession<{ template_id: string | null }>("/api/protocols/template-preference") : Promise.resolve(null),
  ]);

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={<MobileProtocols initialProtocols={items ?? []} templates={templates ?? []} preferredTemplateId={preference?.template_id} readOnly={!canWrite} canReopen={canReopen} />}
        desktop={
          <section className="panel">
            <ProtocolBuilder
              initialProtocols={items ?? []}
              templates={templates ?? []} preferredTemplateId={preference?.template_id}
              readOnly={!canWrite}
              canReopen={canReopen}
            />
          </section>
        }
      />
    </AppShell>
  );
}
