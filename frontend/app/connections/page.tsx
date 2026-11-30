import { ClaudeConnectionsSection } from "@/components/claude-access/claude-connections-section";
import { ConnectionsView } from "@/components/connections/connections-view";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import { AppShell } from "@/components/ui/app-shell";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { CLAUDE_API, claudeFeatureEnabled } from "@/lib/claude-access/paths";
import type { ClaudeAccessMe, ClaudeConnection } from "@/lib/claude-access/types";
import { CALDAV_API, type CalDavConnection } from "@/lib/caldav";
import { can } from "@/lib/permissions";
import { CalendarFeed, CalendarTagOptions, UserMfaOverview } from "@/types/api";

// "Verknuepfungen" im Benutzermenue: eigene Kalender-Abos, fuer jede Rolle erreichbar (welche
// Kalenderarten angeboten werden, entscheidet ConnectionsView anhand der Berechtigungen).
// 1.8: Abschnitt «Claude» (MCP-Connector), nur wenn das Abo das Feature enthält; ob Verein und
// Person freigeschaltet sind, sagt GET /api/claude-access/me (sonst nur ein Hinweis).
export default async function ConnectionsPage() {
  const session = await requireSession();
  const claudeBooked = claudeFeatureEnabled(session);
  const canRead = can(session, "meetings.read");
  const [feeds, claudeMe, claudeConnections, caldav, tagOptions, mfa] = await Promise.all([
    backendFetchWithSession<CalendarFeed[]>("/api/calendar-feeds"),
    claudeBooked ? backendFetchWithSession<ClaudeAccessMe>(CLAUDE_API.me) : Promise.resolve(null),
    claudeBooked ? backendFetchWithSession<ClaudeConnection[]>(CLAUDE_API.connections) : Promise.resolve(null),
    // 1.9: Pendenzen in Apple Erinnerungen (CalDAV) und Tag-Vorschläge für die Filter
    canRead ? backendFetchWithSession<CalDavConnection[]>(CALDAV_API.connections).catch(() => null) : Promise.resolve(null),
    canRead ? backendFetchWithSession<CalendarTagOptions>(CALDAV_API.tagOptions).catch(() => null) : Promise.resolve(null),
    // Zweiter Faktor (eigener oder vom Verein verlangt): Hinweis beim Einschalten des Abhakens
    canRead ? backendFetchWithSession<UserMfaOverview>("/api/users/me/mfa").catch(() => null) : Promise.resolve(null),
  ]);
  const shared = {
    initialFeeds: feeds ?? [],
    permissions: session.permissions,
    caldavConnections: canRead ? caldav ?? [] : null,
    tagOptions: tagOptions ?? { events: [], todos: [] },
    mfaActive: Boolean(mfa && (mfa.required || mfa.has_factors)),
  };
  const claude = (props: { mobile?: boolean }) =>
    claudeMe ? <ClaudeConnectionsSection initialMe={claudeMe} initialConnections={claudeConnections ?? []} {...props} /> : null;
  const tenantName = session.current_tenant?.name ?? "hocX"; // i18n-ok: Produktname als Rueckfall, kein UI-Text

  return (
    <AppShell initialSession={session}>
      <ResponsiveView
        mobile={
          <ConnectionsView
            {...shared}
            tenantName={tenantName}
            mobile
            extra={claude({ mobile: true })}
          />
        }
        desktop={
          <section className="panel">
            <ConnectionsView
              {...shared}
              tenantName={tenantName}
              extra={claude({})}
            />
          </section>
        }
      />
    </AppShell>
  );
}
