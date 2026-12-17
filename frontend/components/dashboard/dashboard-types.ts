// Antwort von GET /api/dashboard (Dashboard-System 1.12, backend/app/services/dashboard_service.py).
// Welche Widgets ein Konto sieht, entscheidet allein der Server (Berechtigungen und Abo); das
// Frontend kennt keine Berechtigungsschlüssel der Widgets.

import type { DashboardFocusId, DashboardQuickAction, DashboardWidgetId, DashboardWidgetSize } from "@/lib/dashboard-catalog.generated";
import type { AttendanceTaskStatus, MyEventItem } from "@/lib/attendance/api";
import type { AttendanceFineListItem, FinanceAccount, FinanceTransaction, NextSessionInfo, OpenFinesSummary, TodoListItem } from "@/types/api";

export type { DashboardFocusId, DashboardQuickAction, DashboardWidgetId, DashboardWidgetSize };

export type DashboardWidgetState = "normal" | "read_only" | "step_up" | "empty" | "error";

export type DashboardLayoutItem = { id: DashboardWidgetId; size: DashboardWidgetSize };

export type DashboardWidget<D = Record<string, unknown>> = {
  state: DashboardWidgetState;
  actions: string[];
  data: D | null;
};

export type DashboardData = {
  layout_version: number;
  focus: DashboardFocusId;
  foci: DashboardFocusId[];
  customized: boolean;
  setup_open: boolean;
  layout: DashboardLayoutItem[];
  available: { id: DashboardWidgetId; sizes: DashboardWidgetSize[]; default_size: DashboardWidgetSize }[];
  quick_actions: DashboardQuickAction[];
  widgets: Partial<Record<DashboardWidgetId, DashboardWidget>>;
};

export type DashboardLayoutResponse = Pick<DashboardData, "layout_version" | "focus" | "foci" | "customized" | "layout">;

// ── Zusammenfassungen je Widget (dashboard_service._<id>) ──

export type SessionData = { sessions: NextSessionInfo[] };
export type TodosData = {
  items: TodoListItem[];
  /** Offene Anmelde-Aufgaben (Design 1.18): eigene Gruppe «Anmeldung» zuoberst, zählt bei «offen» mit */
  attendance?: MyEventItem[];
  open: number;
  overdue: number;
  /** Ohne meetings.read: keine Pendenzen lesbar (Hinweis statt «Gut gemacht», A-9) */
  restricted?: boolean;
  /** Ohne meetings.read_drafts: Pendenzen aus Protokollen erst nach Abschluss */
  drafts_hidden?: boolean;
};
export type AgendaItem = {
  kind: "event" | "deadline";
  id: string;
  title: string;
  date: string;
  /** Ende eines mehrtägigen Termins (1.13), sonst null */
  end_date?: string | null;
  time: string | null;
  sub: string;
  /** Termin-Kategorie (event_category.id, 5 = Ferien & Feiertage), bei Fristen null */
  category_id?: number | null;
  /** Ferien & Feiertage: ruhige Info-Zeile */
  quiet?: boolean;
  /** Frist eines einzelnen Elements (1.13): Name und Referenz des Elements, Fortschritt 0/1 bzw. 1/1 */
  element?: string | null;
  element_ref?: string | null;
  /** Fristen: Fortschritt der Abgabe */
  submitted?: number;
  total?: number;
  /** Eigener Antwortstatus der Anmeldung (Design 1.18), nur bei Terminen mit «Anmeldung erforderlich» */
  attendance?: AttendanceTaskStatus | null;
};
export type AgendaData = { items: AgendaItem[]; days?: number };
export type CurrencyTotal = { currency_label: string; amount: number };
export type MyFinesData = { items: AttendanceFineListItem[]; count: number; totals: CurrencyTotal[] };
export type FinesData = { items: AttendanceFineListItem[]; summary: OpenFinesSummary };
export type CashData = { accounts: FinanceAccount[] };
export type TxData = { items: (FinanceTransaction & { account_name: string; currency_label: string })[] };
export type ChartData = {
  currency_label: string;
  months: { month: string; income: number; expense: number }[];
  /** «cycle» = aktuelles Geschäftsjahr (Hauptzyklus), «rolling» = letzte 12 Monate (kein Hauptzyklus) */
  basis?: "cycle" | "rolling";
  period_start?: string;
  period_end?: string;
  cycle_name?: string | null;
};
export type ProtocolItem = { id: string; title: string; protocol_number: string | null; protocol_date: string | null; status: string };
export type ProtocolListData = { items: ProtocolItem[]; count: number };
export type PackagesData = { items: { id: string; name: string; item_count: number; open_todo_count: number }[]; count: number };
export type SubsData = { items: { id: string; title: string; deadline: string | null; submitted: number; total: number }[]; count: number };
export type ReviewData = { items: { id: string; title: string; submitted: number; total: number }[]; count: number };
export type FilesData = { items: { id: string; original_name: string; created_at: string; is_image: boolean; mime_type: string | null; ref_label: string | null }[] };
export type OrgData = {
  setup: { open: boolean; done: number; total: number; mode?: "wizard" | "card" | "off" };
  storage: { used_bytes: number; quota_bytes: number; percent: number; warning: boolean } | null;
  dpa_pending: boolean;
};
export type AccessData = { logins: number; with_mfa: number; pending_email: number };
export type SecurityData = { failures_24h: number; accounts_with_failures_24h: number; new_device_logins_7d: number; blocked_24h: number; warnings: number };
export type AttendData = { year: number };

/** Anzahlen je Termin (1.12): Teilnehmende und Zahlen-Spezialfelder (backend dashboard_service._counts). */
export type CountsData = {
  events: { id: string; title: string; event_date: string; values: Partial<Record<"participant_count" | "spezial_count1" | "spezial_count2" | "spezial_count3", number>> }[];
  empty: boolean;
};
