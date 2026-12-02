import { ConnectionsView } from "@/components/connections/connections-view";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { CALDAV_API, type CalDavConnection, type CalDavWritePolicy } from "@/lib/caldav";
import { CLAUDE_API, claudeFeatureEnabled } from "@/lib/claude-access/paths";
import type { ClaudeAccessMe, ClaudeConnection } from "@/lib/claude-access/types";
import { can } from "@/lib/permissions";
import type { CalendarFeed, CalendarTagOptions, SessionInfo, UserMfaOverview } from "@/types/api";

type ConnectionsData = {
  session: SessionInfo;
  feeds: CalendarFeed[];
  caldav: CalDavConnection[] | null;
  tagOptions: CalendarTagOptions;
  mfaActive: boolean;
  /** Abhaken für ein neues Gerät (Assistent), null ohne Leserecht bzw. wenn nicht ladbar */
  writePolicy: CalDavWritePolicy | null;
  claude: { me: ClaudeAccessMe; connections: ClaudeConnection[] } | null;
};

/**
 * Serverdaten von «Mein Profil › Verbindungen» (vorher app/connections/page.tsx): Kalender-Abos für
 * jede Rolle; Apple Erinnerungen, Tag-Vorschläge und MFA-Hinweis mit meetings.read; Claude nur, wenn
 * das Abo das Feature enthält (ob Verein und Person freigeschaltet sind, sagt GET /me).
 */
export async function loadConnections(): Promise<ConnectionsData> {
  const session = await requireSession();
  const claudeBooked = claudeFeatureEnabled(session);
  const canRead = can(session, "meetings.read");
  const [feeds, claudeMe, claudeConnections, caldav, tagOptions, mfa, policy] = await Promise.all([
    backendFetchWithSession<CalendarFeed[]>("/api/calendar-feeds"),
    claudeBooked ? backendFetchWithSession<ClaudeAccessMe>(CLAUDE_API.me) : Promise.resolve(null),
    claudeBooked ? backendFetchWithSession<ClaudeConnection[]>(CLAUDE_API.connections) : Promise.resolve(null),
    canRead ? backendFetchWithSession<CalDavConnection[]>(CALDAV_API.connections).catch(() => null) : Promise.resolve(null),
    canRead ? backendFetchWithSession<CalendarTagOptions>(CALDAV_API.tagOptions).catch(() => null) : Promise.resolve(null),
    // Zweiter Faktor (eigener oder vom Verein verlangt): Hinweis beim Einschalten des Abhakens
    canRead ? backendFetchWithSession<UserMfaOverview>("/api/users/me/mfa").catch(() => null) : Promise.resolve(null),
    canRead ? backendFetchWithSession<{ write_policy: CalDavWritePolicy }>(CALDAV_API.writePolicy).catch(() => null) : Promise.resolve(null),
  ]);
  return {
    session,
    feeds: feeds ?? [],
    caldav: canRead ? caldav ?? [] : null,
    tagOptions: tagOptions ?? { events: [], todos: [] },
    mfaActive: Boolean(mfa && (mfa.required || mfa.has_factors)),
    writePolicy: policy?.write_policy ?? null,
    claude: claudeMe ? { me: claudeMe, connections: claudeConnections ?? [] } : null,
  };
}

export async function ConnectionsContent({ data }: { data: Promise<ConnectionsData> }) {
  const { session, feeds, caldav, tagOptions, mfaActive, writePolicy, claude } = await data;
  const tenantName = session.current_tenant?.name ?? "hocX"; // i18n-ok: Produktname als Rueckfall, kein UI-Text
  return (
    <ConnectionsView
      initialFeeds={feeds}
      permissions={session.permissions}
      tenantName={tenantName}
      caldavConnections={caldav}
      tagOptions={tagOptions}
      mfaActive={mfaActive}
      writePolicy={writePolicy}
      claude={claude}
    />
  );
}
