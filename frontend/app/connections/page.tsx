import { ClaudeConnectionsSection } from "@/components/claude-access/claude-connections-section";
import { ConnectionsView } from "@/components/connections/connections-view";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { CLAUDE_API, claudeFeatureEnabled } from "@/lib/claude-access/paths";
import type { ClaudeAccessMe, ClaudeConnection } from "@/lib/claude-access/types";
import { CalendarFeed } from "@/types/api";

// "Verknuepfungen" im Benutzermenue: eigene Kalender-Abos, fuer jede Rolle erreichbar (welche
// Kalenderarten angeboten werden, entscheidet ConnectionsView anhand der Berechtigungen).
// 1.8: Abschnitt «Claude» (MCP-Connector), nur wenn das Abo das Feature enthält; ob Verein und
// Person freigeschaltet sind, sagt GET /api/claude-access/me (sonst nur ein Hinweis).
export default async function ConnectionsPage() {
  const session = await requireSession();
  const claudeBooked = claudeFeatureEnabled(session);
  const [feeds, claudeMe, claudeConnections] = await Promise.all([
    backendFetchWithSession<CalendarFeed[]>("/api/calendar-feeds"),
    claudeBooked ? backendFetchWithSession<ClaudeAccessMe>(CLAUDE_API.me) : Promise.resolve(null),
    claudeBooked ? backendFetchWithSession<ClaudeConnection[]>(CLAUDE_API.connections) : Promise.resolve(null),
  ]);
  const claude = (props: { mobile?: boolean }) =>
    claudeMe ? <ClaudeConnectionsSection initialMe={claudeMe} initialConnections={claudeConnections ?? []} {...props} /> : null;
  const tenantName = session.current_tenant?.name ?? "hocX"; // i18n-ok: Produktname als Rueckfall, kein UI-Text

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={
          <ConnectionsView
            initialFeeds={feeds ?? []}
            permissions={session.permissions}
            tenantName={tenantName}
            mobile
            extra={claude({ mobile: true })}
          />
        }
        desktop={
          <section className="panel">
            <ConnectionsView
              initialFeeds={feeds ?? []}
              permissions={session.permissions}
              tenantName={tenantName}
              extra={claude({})}
            />
          </section>
        }
      />
    </AppShell>
  );
}
