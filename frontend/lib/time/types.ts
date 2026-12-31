// Typen der Zeiterfassung (1.19 P6 Backend, P7 Oberfläche) - Spiegel von backend/app/schemas/time_tracking.py.
// Bewusst in einer eigenen Datei statt in types/api.ts: die Zeit-Oberfläche entsteht parallel zu Projekten und
// Geschäftspartnern, so bleibt die geteilte Typdatei unberührt.

export type TimeStatus = "draft" | "submitted" | "approved" | "rejected" | "billed";
export type TimeGroupBy = "project" | "person" | "activity";

export type TimeRef = { id: string | null; name: string };
export type TimeProjectRef = { id: string; number: number; title: string };

export type TimeEntry = {
  id: string;
  person: TimeRef;
  entered_by_other: boolean;
  /** null: Projekt für diese Person nicht (mehr) sichtbar - Minuten bleiben, der Titel nicht */
  project: TimeProjectRef | null;
  activity: TimeRef | null;
  work_date: string;
  start_time: string | null;
  end_time: string | null;
  break_minutes: number | null;
  /** Erfasst (so getippt) */
  minutes: number;
  /** Gerundet je Eintrag (Viertelstunde bzw. 6 Minuten, kaufmännisch) - diese Zahl wird verrechnet */
  rounded_minutes: number;
  rounding_unit: number;
  billable: boolean;
  description: string | null;
  status: TimeStatus;
  reject_reason: string | null;
  submitted_at: string | null;
  decided_at: string | null;
  corrected_at: string | null;
  correction_reason: string | null;
  rate_rappen: number | null;
  /** Benutzerführung vom Backend (time_service.abilities): ändern, freigeben/zurückweisen, korrigieren */
  can_edit?: boolean;
  can_decide?: boolean;
  can_correct?: boolean;
  lock_version: number;
};

export type TimeEntryList = { items: TimeEntry[]; total: number };

export type TimeActivity = {
  id: string;
  name: string;
  billable_default: boolean;
  /** Nur für Einrichtung und «Alle Zeiten ansehen» */
  rate_rappen: number | null;
  /** Ertragskonto der Rechnungszeilen (nur Einrichtung/«Alle Zeiten»); null = Konto der Verrechnung */
  income_account?: { id: string; number: string | null; name: string | null; book_id: string | null } | null;
  /** Konto hinterlegt (auch ohne Leserecht Finanzen, dann ohne Einzelheiten) */
  has_income_account?: boolean;
  sort_index: number;
  archived_at: string | null;
  lock_version: number;
};

export type TimeRate = {
  id: string;
  valid_from: string;
  rate_rappen: number;
  scope: "base" | "project" | "partner";
  project_id: string | null;
  partner_id: string | null;
};

export type TimeSettings = { rounding_unit: 15 | 6; text_required: boolean; week_reminder: boolean; lock_version: number };
/** Gesperrter Monat; `locked_by` = Anzeigename der sperrenden Person (null: Konto gelöscht) */
export type TimeLock = { month: string; locked_at: string; locked_by?: string | null };

export type TimeReportGroup = {
  key: TimeRef | TimeProjectRef | null;
  minutes: number;
  billable_minutes: number;
  entries: number;
  amount_rappen: number | null;
};

export type TimeReport = {
  group_by: TimeGroupBy;
  groups: TimeReportGroup[];
  minutes: number;
  billable_minutes: number;
  entries: number;
  amount_rappen: number | null;
  amount_rule: string;
};

export type TimeBatchResult = { count: number; submitted?: number | null; approved?: number | null };

/** Projekt, auf das Zeit erfasst werden kann (aus /api/projects + /api/project-types). */
export type TimeProjectOption = {
  id: string;
  number: number;
  title: string;
  status: string;
  /** Projektart verlangt eine Freigabe (sonst gilt Eingereichtes als freigegeben) */
  approvalRequired: boolean;
  /** Geplant/aktiv und Projektart mit Zeiterfassung - sonst nur lesen */
  open: boolean;
  leaderId: string | null;
};

/** Felder beim Anlegen/Ändern (Backend EntryCreate/EntryUpdate). */
export type TimeEntryInput = {
  project_id?: string;
  activity_id?: string;
  work_date?: string;
  minutes?: number | null;
  start_time?: string | null;
  end_time?: string | null;
  break_minutes?: number | null;
  billable?: boolean;
  description?: string | null;
  person_id?: string | null;
};
