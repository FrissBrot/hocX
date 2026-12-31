// Typen der Projekt-API (1.19 P1 Kern, P2/P4 Projektakte). Eigene Datei statt types/api.ts, damit die
// parallelen Pakete (Partner, Zeit) nicht dieselbe grosse Datei anfassen.

export type ProjectStatus = "planned" | "active" | "paused" | "closed" | "cancelled";
export type ProjectOpenStatus = "planned" | "active" | "paused";
export type ProjectTerm = "event" | "project" | "order" | "mandate";
export type ProjectBillingMode = "none" | "effort";
export type ProjectLinkKind = "event" | "protocol" | "template" | "todo" | "submission" | "album" | "file";
export type ProjectTab = "overview" | "todos" | "events" | "protocols" | "files" | "photos" | "submissions" | "time" | "finances" | "history";

export const PROJECT_TABS: ProjectTab[] = ["overview", "todos", "events", "protocols", "files", "photos", "submissions", "time", "finances", "history"];

/** Reiter mit verknüpften Objekten → Art der Verknüpfung */
export const TAB_KIND: Partial<Record<ProjectTab, ProjectLinkKind>> = {
  todos: "todo",
  events: "event",
  protocols: "protocol",
  files: "file",
  photos: "album",
  submissions: "submission",
};

export type ProjectPersonRef = { id: string; display_name: string };
export type ProjectPartnerRef = { id: string; number: number; display_name: string };
export type ProjectTypeRef = { id: string; system_key: string | null; name: string | null; term: ProjectTerm };

export type ProjectListItem = {
  id: string;
  number: number;
  title: string;
  type: ProjectTypeRef | null;
  status: ProjectStatus;
  start_date: string | null;
  end_date: string | null;
  leader: ProjectPersonRef | null;
  partner: ProjectPartnerRef | null;
  archived: boolean;
  location: string | null;
  /** Nur mit `stats=true`: Stand wie in der Übersicht, nur aus Sichtbarem */
  stats?: ProjectListStats | null;
};

export type ProjectListStats = {
  light: ProjectTrafficLight["level"];
  reason: ProjectTrafficReason | null;
  todos_open: number | null;
  minutes_recorded: number | null;
  budget_minutes: number | null;
  next_event: { id: string; title: string; date: string } | null;
};

export type ProjectListResponse = { items: ProjectListItem[]; total: number };

export type ProjectRead = {
  id: string;
  number: number;
  title: string;
  type: ProjectTypeRef | null;
  status: ProjectStatus;
  start_date: string | null;
  end_date: string | null;
  leader: ProjectPersonRef | null;
  deputy: ProjectPersonRef | null;
  partner: ProjectPartnerRef | null;
  partner_hidden: boolean;
  location: string | null;
  description: string | null;
  tags: string[];
  circle_id: string | null;
  classification: number;
  /** Nur mit Recht auf die Nachkalkulation (sonst null) */
  billing_mode: ProjectBillingMode | null;
  /** Nur mit Stunden-Sicht (sonst null) */
  budget_minutes: number | null;
  /** Nur mit Recht auf die Nachkalkulation (sonst null) */
  budget_rappen: number | null;
  /** Kostenziel/Verrechnungsart sichtbar und änderbar */
  finances_visible?: boolean;
  /** Stundenbudget sichtbar */
  hours_visible?: boolean;
  closed_at: string | null;
  closed_by?: ProjectPersonRef | null;
  closed_reason: string | null;
  reopened_at: string | null;
  reopened_reason: string | null;
  archived_at: string | null;
  lock_version: number;
  created_at: string;
  updated_at: string;
  can_edit: boolean;
  can_manage: boolean;
  /** Art fix: Zeit, Rechnungen oder Positionen hängen schon am Projekt */
  type_locked?: boolean;
};

export type ProjectTypeRead = {
  id: string;
  system_key: string | null;
  name: string | null;
  term: ProjectTerm;
  tabs: ProjectTab[];
  time_enabled: boolean;
  approval_required: boolean;
  project_required_for_time: boolean;
  default_circle_id: string | null;
  sort_index: number;
  archived_at: string | null;
  lock_version: number;
  /** Projekte dieser Art (nur für «Projekte verwalten», sonst null) */
  project_count?: number | null;
};

export type ProjectLinkedItem = {
  kind: ProjectLinkKind;
  id: string;
  title: string;
  date: string | null;
  status: string | null;
  classification: number | null;
  writable: boolean;
  /** Pendenz als Meilenstein markiert (1.19, Migration 2470) */
  milestone?: boolean;
};

export type ProjectLinkedItems = { items: ProjectLinkedItem[]; truncated: boolean };

export type ProjectTrafficReason = {
  code: "todos_overdue" | "hours_over" | "hours_high" | "end_passed" | "end_soon";
  level: "warning" | "danger";
  tab: ProjectTab;
  count: number | null;
  percent: number | null;
  days: number | null;
};

export type ProjectTrafficLight = { level: "green" | "yellow" | "red" | "grey"; reasons: ProjectTrafficReason[] };

export type ProjectOverview = {
  counts: Partial<Record<ProjectLinkKind, number | null>>;
  truncated: boolean;
  todos_open: number;
  todos_overdue: number;
  next_todos: ProjectLinkedItem[];
  next_events: ProjectLinkedItem[];
  minutes_recorded: number | null;
  budget_minutes: number | null;
  traffic_light: ProjectTrafficLight;
  /** Meilenstein-Zeitstrahl: sichtbare Pendenzen mit Markierung, nach Fälligkeit */
  milestones?: ProjectLinkedItem[];
  /** Nur mit Leserecht der Verrechnung: verrechnet bzw. noch nicht verrechnet (Rappen) */
  billed_rappen?: number | null;
  unbilled_rappen?: number | null;
};

export type ProjectCloseCheck = {
  todos_open: number;
  time_draft: number | null;
  time_submitted: number | null;
  unbilled_minutes: number | null;
  unbilled_rappen: number | null;
  invoices_open: number | null;
  supplier_invoices_open: number | null;
  blocked: boolean;
};

export type ProjectLinkCandidate = { id: string; title: string; date: string | null; linked_elsewhere: boolean };

export type ProjectHistoryEntry = {
  at: string;
  action: "created" | "updated" | "status_changed" | "closed" | "cancelled" | "reopened" | "archived" | "restored" | "linked" | "unlinked"
    | "milestone_set" | "milestone_cleared";
  actor_name: string | null;
  fields: string[];
  kind: ProjectLinkKind | null;
  item_id: string | null;
  item_title: string | null;
  status_from: string | null;
  status_to: string | null;
};

/** Notiz der Projektakte (Reiter «Verlauf», 1.19 Migration 2470) */
export type ProjectNote = { id: string; body: string; author_name: string | null; created_at: string; can_delete: boolean };
export type ProjectNotes = { items: ProjectNote[]; can_add: boolean };

/** Zusammenstellung der Rechte für die Oberfläche (Benutzerführung; das Backend prüft jede Abfrage). */
export type ProjectAccess = {
  manage: boolean;
  meetingsRead: boolean;
  meetingsEdit: boolean;
  financesRead: boolean;
  accounting: boolean;
  billingRead: boolean;
  billingManage: boolean;
  partners: boolean;
  time: boolean;
  timeTrack: boolean;
  participantsRead: boolean;
  /** Vereins-Sicht «Anlässe» (ohne Kunde, Stunden, Verrechnung) */
  eventView: boolean;
};
