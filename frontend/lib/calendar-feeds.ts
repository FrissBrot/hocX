import type { CalendarFeedKind } from "@/types/api";

// Kalender-Abos ("Verknuepfungen"): Hilfsfunktionen fuer die Abo-Links. Das Backend liefert nur
// den relativen Pfad (/api/public/calendar/<token>.ics) - /api liegt immer auf derselben Origin
// wie das Frontend (Traefik bzw. Next-Rewrite), daher wird hier die eigene Origin vorangestellt.

export function calendarFeedUrl(path: string, origin: string): string {
  return `${origin}${path}`;
}

/** webcal:// oeffnet auf iPhone/iPad/Mac direkt den "Kalender abonnieren"-Dialog. */
export function appleSubscribeUrl(path: string, origin: string): string {
  return calendarFeedUrl(path, origin).replace(/^https?:\/\//, "webcal://");
}

/** Google Kalender: "Per URL hinzufuegen" mit vorausgefuellter Adresse. */
export function googleSubscribeUrl(path: string, origin: string): string {
  return `https://calendar.google.com/calendar/render?cid=${encodeURIComponent(appleSubscribeUrl(path, origin))}`;
}

/** Outlook im Web (outlook.com/Microsoft 365): «Aus dem Internet abonnieren» mit Adresse und Namen. */
export function outlookSubscribeUrl(path: string, origin: string, name: string): string {
  return `https://outlook.live.com/calendar/0/addfromweb?url=${encodeURIComponent(calendarFeedUrl(path, origin))}&name=${encodeURIComponent(name)}`;
}

/** Spiegelt calendar_feed_service.can_subscribe: beide Abos mit meetings.read - dieselbe
 * Berechtigung wie die Termin- und Aufgabenlisten selbst. */
export function canSubscribeCalendar(permissions: readonly string[] | null | undefined, kind: CalendarFeedKind): boolean {
  return (kind === "events" || kind === "todos") && (permissions ?? []).includes("meetings.read");
}

/** «Mein Profil › Verbindungen» (1.9.1; früher /connections, leitet dauerhaft hierher weiter). */
export const CONNECTIONS_HREF = "/profile/connections";

/** Sprungziele der Blöcke auf der Verbindungsseite (bleiben auch als kurze «Einrichten»-Zeile stehen). */
export const CONNECTIONS_ANCHORS = {
  calendar: "connections-calendar",
  reminders: "connections-reminders",
  claude: "connections-claude",
} as const;

export function connectionsHref(anchor?: keyof typeof CONNECTIONS_ANCHORS): string {
  return anchor ? `${CONNECTIONS_HREF}#${CONNECTIONS_ANCHORS[anchor]}` : CONNECTIONS_HREF;
}
