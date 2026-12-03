// Anlässe und Lager aus hitobito (1.12, backend routes/hitobito_events.py): Typen, Zielfelder und
// reine Hilfen ohne React. Zahlen je Rolle stammen aus hitobito, Namen nie.

export type EventLinkState = "pending" | "linked" | "ignored" | "unlinked";

export type RoleStat = { total: number; linked: number; kind: "leader" | "helper" | "participant" | "other"; key: string };
export type EventStats = { roles: Record<string, RoleStat>; participations: number; guests: number };

export type EventFieldMap = {
  title: boolean; dates: boolean; location: boolean; description: boolean; cancelled: boolean;
  texts: Record<string, string | null>; times: Record<string, string | null>; category_id: number | null; tag: string | null;
};
export type EventRoleTarget = { people: string | null; count: string | null };
export type EventRoleMap = Record<string, EventRoleTarget>;

export type EventSuggestion = { id: string; title: string; event_date: string; event_end_date: string | null; score: number; same_day: boolean; similar_title: boolean };

export type EventLink = {
  id: string; external_id: string; state: EventLinkState; remote_state: "active" | "cancelled" | "deleted";
  title: string; type: string; starts_on: string | null; ends_on: string | null; start_time: string | null; end_time: string | null;
  location: string | null; has_description: boolean; motto: string | null; cost: string | null; stats: EventStats;
  field_map: EventFieldMap; role_map: EventRoleMap; from_rule: boolean; auto_apply: boolean;
  event: { id: string; title: string; event_date: string; event_end_date: string | null } | null;
  unlinked_people: number; suggestions: EventSuggestion[];
};

export type EventsStatus = {
  enabled: boolean; last_success_at: string | null; last_attempt_at: string | null; next_sync_at: string | null;
  last_error_code: string | null; counts: Record<EventLinkState | "deleted", number>;
};
export type EventLinkPage = { status: EventsStatus; items: EventLink[] };

export const STANDARD_KEYS = ["title", "dates", "location", "description", "cancelled"] as const;
export const PEOPLE_TARGETS = ["leadership_ids", "participant_ids", "organizer_ids", "spezial1_ids", "spezial2_ids", "spezial3_ids"] as const;
export const COUNT_TARGETS = ["participant_count", "spezial_count1", "spezial_count2", "spezial_count3"] as const;
export const TEXT_SOURCES = ["motto", "cost"] as const;
export const TEXT_TARGETS = ["spezial_text1", "spezial_text2", "spezial_text3"] as const;
export const TIME_SOURCES = ["start_time", "end_time"] as const;
export const TIME_TARGETS = ["spezial_time1", "spezial_time2"] as const;
export const ROLE_KINDS = ["leader", "helper", "participant", "other"] as const;

export type RoleRow = { key: string; group: boolean; kind: string; roleKey: string; total: number; linked: number };

/** Zeilen der Rollen-Zuordnung: je Rollengruppe eine Zeile (gilt für alle ihre Rollen), darunter
 * die Rollentypen des Anlasses (eigene Zuordnung geht vor; leer = wie die Gruppe). */
export function roleRows(link: Pick<EventLink, "stats">, roleMap: EventRoleMap): RoleRow[] {
  const roles = Object.entries(link.stats?.roles ?? {});
  const rows: RoleRow[] = [];
  for (const kind of ROLE_KINDS) {
    const members = roles.filter(([, stat]) => stat.kind === kind);
    const groupKey = `kind:${kind}`;
    if (members.length === 0 && !roleMap[groupKey]) continue;
    rows.push({
      key: groupKey, group: true, kind, roleKey: kind,
      total: members.reduce((sum, [, stat]) => sum + stat.total, 0), linked: members.reduce((sum, [, stat]) => sum + stat.linked, 0),
    });
    for (const [type, stat] of members.sort(([a], [b]) => a.localeCompare(b))) {
      rows.push({ key: type, group: false, kind, roleKey: stat.key, total: stat.total, linked: stat.linked });
    }
  }
  return rows;
}

/** Zahlen für die Liste: Teilnehmende und Leitung (alle Teilnahmen, auch nicht verknüpfte). */
export function summaryCounts(link: Pick<EventLink, "stats" | "role_map">): { participants: number; leaders: number; unlinked: number } {
  let participants = 0;
  let leaders = 0;
  let unlinked = 0;
  for (const [type, stat] of Object.entries(link.stats?.roles ?? {})) {
    if (stat.kind === "participant") participants += stat.total;
    if (stat.kind === "leader") leaders += stat.total;
    const entry = link.role_map?.[type] ?? link.role_map?.[`kind:${stat.kind}`];
    if (entry?.people) unlinked += Math.max(0, stat.total - stat.linked);
  }
  return { participants, leaders, unlinked };
}
