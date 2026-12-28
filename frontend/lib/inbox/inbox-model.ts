// Benachrichtigungen in der App (1.11): reine Hilfen ohne React (Texte, Ziele, Gruppen).
// Übersetzungen nehmen `t` als Parameter (CLAUDE.md i18n Regel 3).

import type { InboxItem } from "@/types/api";

type TFunc = {
  (key: string, values?: Record<string, string | number>): string;
  has: (key: string) => boolean;
};

/** Bereiche der Seite «Benachrichtigungen» (Design: Kategorien links). Kategorien ohne Eintrag
 * (z. B. neue Kategorien anderer Pakete) erscheinen unter «Alle». */
export const INBOX_GROUPS = ["todos", "approvals", "fines", "submissions", "background", "connections", "security", "org"] as const;
export type InboxGroup = (typeof INBOX_GROUPS)[number];

export const GROUP_CATEGORIES: Record<InboxGroup, string[]> = {
  todos: ["todo_new", "todo_reminders", "todo_submissions", "setup_reminders", "events", "event_reminders", "meeting_mail"],
  approvals: ["approvals"],
  fines: ["fines"],
  submissions: ["submission_changes", "submission_arrivals"],
  background: ["exports", "imports"],
  connections: ["integrations", "integration_events"],
  security: ["security_logins", "account", "circle_changes", "publication"],
  // Für Vereins-Admins (Kategorien mit settings.manage)
  org: ["platform_notices", "platform_announcements", "claude_access", "storage_alerts"],
};

export function groupOfCategory(category: string): InboxGroup | null {
  return INBOX_GROUPS.find((group) => GROUP_CATEGORIES[group].includes(category)) ?? null;
}

/** Übersetzungsschlüssel einer Art: "todo.assigned" → "todo_assigned" */
export function kindKey(kind: string): string {
  return kind.replace(/[^a-z0-9]+/gi, "_");
}

function values(item: InboxItem): Record<string, string | number> {
  // source: Name der Datenbank (Anlässe aus MiData …); ältere Einträge ohne source fallen auf den Titel
  // (Name der Verbindung) zurück, sonst wirft next-intl FORMATTING_ERROR
  // confidential: vertraulicher Termin ohne Titel (K6); ältere Einträge haben das Feld nicht
  return { source: item.title, confidential: "no", ...item.params, title: item.title, count: item.count };
}

/** Eintrag zu einem vertraulichen Objekt (K7): der Server liefert weder Titel noch Inhalt
 * (`params.confidential = "yes"`). Termine (K6) wählen den Text selbst per ICU-Auswahl. */
function isNeutral(item: InboxItem): boolean {
  return item.params?.confidential === "yes" && !item.kind.startsWith("event.");
}

export function inboxTitle(item: InboxItem, t: TFunc): string {
  const key = `kinds.${kindKey(item.kind)}.title`;
  if (item.kind === "platform.announcement" && item.title) return item.title;
  if (isNeutral(item)) {
    const neutral = `kinds.${kindKey(item.kind)}.confidential`;
    return t.has(neutral) ? t(neutral, values(item)) : t("kinds.confidential.title");
  }
  return t.has(key) ? t(key, values(item)) : item.title || t("kinds.fallback.title");
}

export function inboxSubtitle(item: InboxItem, t: TFunc, formatDay: (iso: string) => string): string {
  const key = isNeutral(item) ? "kinds.confidential.sub" : `kinds.${kindKey(item.kind)}.sub`;
  if (!t.has(key)) return "";
  const params = values(item);
  if (typeof params.due === "string") params.due = formatDay(params.due);
  if (typeof params.amount_rp === "number") params.amount = (params.amount_rp / 100).toFixed(2);
  return t(key, params);
}

export type InboxBadge = { tone: "danger" | "warning" | "neutral"; key: string } | null;

/** Kennzeichen: erledigt (neutral), überfällig/droht. Sicherheitshinweise bewusst ohne Warnfarbe. */
export function inboxBadge(item: InboxItem): InboxBadge {
  if (item.resolved) return { tone: "neutral", key: "badge.resolved" };
  if (item.kind === "todo.overdue") return { tone: "danger", key: "badge.overdue" };
  if (item.kind === "todo.due_soon" || item.kind === "fine.upcoming") return { tone: "warning", key: "badge.dueSoon" };
  return null;
}

/** Ziel in der App. Mitteilungen ohne eigenes Objekt (notice) öffnen sich in der Glocke selbst. */
export function inboxHref(item: InboxItem): string | null {
  const ref = encodeURIComponent(item.subject_ref);
  switch (item.subject_type) {
    case "todo":
      return `/todos?todo=${ref}`;
    case "fine":
      return `/fines?fine=${ref}`;
    case "submission_assignment":
      return "/submission-assignments";
    case "export":
      return "/tenant-settings/privacy?tab=export";
    case "import_job":
      return `/files/import?job=${ref}`;
    case "integration":
      return "/tenant-settings/external-sources";
    case "event":
      // Anwesenheit pro Termin (1.16): Abmeldungen -> Termin; eigene Rückmeldung ist seit Design 1.18
      // in der Übersicht («Meine Pendenzen»/«Termine & Fristen»), kein eigenes Menü mehr.
      return item.kind === "event.declined" ? `/events?event=${ref}` : "/";
    case "approval":
      // Anfrage mit Entscheid (1.20 K12): Entscheid in «Meine Aufgaben», eigene Anfrage unter «Meine Anfragen»
      return item.kind === "approval.decided" || item.kind === "expense.paid" ? `/my-tasks?view=mine&request=${ref}` : `/my-tasks?request=${ref}`;
    case "supplier_invoice":
      return "/finances/supplier-invoices";
    case "circle":
      return `/users/reading-circles?circle=${ref}`;
    case "protocol":
      // Veröffentlichung zurückgezogen (1.16, K9-Zusatz)
      return `/protocols/${ref}`;
    case "publication":
      // Dateien/Alben zurückgezogen (1.17, K9-O1): ohne Namen, darum die Dateiübersicht
      return "/files";
    case "hitobito_events":
      return `/tenant-settings/external-sources?hitobito_events=${ref}`;
    case "account":
      return "/profile/security";
    case "claude_connection":
      return item.kind === "claude.daily_limit" ? "/tenant-settings/claude" : "/profile/connections";
    case "dpa":
      return "/tenant-settings/privacy?dpa=review";
    case "charge":
    case "storage":
      return "/tenant-settings/abo";
    case "nonprofit":
      return "/tenant-settings/abo?tab=nonprofit";
    case "package_request":
      // Paket-Anfrage gebucht/abgelehnt (1.17 B2): Reiter der Art in Abo & Nutzung
      return ref === "storage" ? "/tenant-settings/abo?tab=storage" : "/tenant-settings/abo?tab=assistant";
    default:
      return null;
  }
}

export type DayBucket = "today" | "yesterday" | "week" | "older";

export function dayBucket(iso: string, now: Date = new Date()): DayBucket {
  const date = new Date(iso);
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const day = 24 * 60 * 60 * 1000;
  const time = date.getTime();
  if (time >= startOfToday) return "today";
  if (time >= startOfToday - day) return "yesterday";
  if (time >= startOfToday - 6 * day) return "week";
  return "older";
}

export function groupByDay(items: InboxItem[], now: Date = new Date()): { bucket: DayBucket; items: InboxItem[] }[] {
  const order: DayBucket[] = ["today", "yesterday", "week", "older"];
  return order
    .map((bucket) => ({ bucket, items: items.filter((item) => dayBucket(item.updated_at, now) === bucket) }))
    .filter((group) => group.items.length > 0);
}
