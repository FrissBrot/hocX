// Anwesenheit pro Termin (1.16, backend routes/event_attendance.py). Abmeldegründe liefert das
// Backend nur der Person selbst und wer die Anwesenheit des Termins erfasst.

export type Rsvp = "accepted" | "declined";
export type AttendanceStatus = "present" | "late" | "excused" | "absent";
export type ReasonCategory = "none" | "work" | "holiday" | "health" | "other";

export const REASON_CATEGORIES: ReasonCategory[] = ["none", "work", "holiday", "health", "other"];
export const ATTENDANCE_STATUS_VALUES: AttendanceStatus[] = ["present", "late", "excused", "absent"];
/** Abmeldefristen zur Auswahl (Stunden vor Beginn); 0 = bis Beginn. */
export const DEADLINE_HOURS = [0, 12, 24, 48, 72, 168];

export type AttendanceCounts = {
  invited: number;
  accepted: number;
  declined: number;
  open: number;
  present: number;
  late: number;
  excused: number;
  absent: number;
  /** davon per persönlichem Link geantwortet (1.19 D1) */
  via_link?: number;
};

export type AttendanceReason = { category: ReasonCategory; note: string | null };

export type AttendanceRow = {
  participant_id: string | null;
  name: string;
  expected: "expected" | "optional" | "guest";
  rsvp: Rsvp | null;
  rsvp_at: string | null;
  rsvp_late: boolean;
  rsvp_channel: "app" | "link" | "leitung" | null;
  status: AttendanceStatus | null;
  no_longer_invited: boolean;
  reason: AttendanceReason | null;
};

export type CircleRef = { id: string; name: string };

export type EventAttendance = {
  event_id: string;
  title: string;
  event_date: string;
  event_end_date: string | null;
  start_time: string | null;
  location: string | null;
  attendance_enabled: boolean;
  closed: boolean;
  invitation_circle: CircleRef | null;
  effective_circle: CircleRef | null;
  default_source: "template" | "tag" | null;
  default_label: string | null;
  rsvp_deadline_hours: number | null;
  effective_deadline_hours: number | null;
  deadline_at: string | null;
  /** Anmeldeschluss am Termin (1.18): fester Zeitpunkt (ISO), null = kein Schluss. */
  rsvp_deadline_at: string | null;
  can_manage: boolean;
  list_visible: boolean;
  /** Sichtbarkeit der An-/Abmeldeliste pro Termin (1.18): Einstellung am Termin (null = Vorgabe der
   * Organisation) und der daraus wirksame Wert für den Schalter. */
  attendance_list_visible: boolean | null;
  attendance_list_visible_effective: boolean;
  /** Erinnerung an den Termin (1.19 D2): Schalter am Termin und was gilt */
  reminders_off?: boolean;
  reminder_state?: "org_off" | "event_off" | "on" | "none";
  reminder_days?: number[];
  reminder_audience?: "invited" | "unanswered" | "accepted";
  reminder_source?: "org" | "template" | "tag";
  reminder_next?: string | null;
  counts: AttendanceCounts;
  rows: AttendanceRow[];
  me: AttendanceRow | null;
  protocols: { id: string; title: string | null; status: string }[];
  /** Ansprechperson(en) des Termins; nur gesetzt, wenn nicht mehr an-/abgemeldet werden kann (Design 1.18). */
  contact: string | null;
  /** An-/Abmelden per Link (1.19 D1): Schalter, gilt tatsächlich (Anwesenheit, Stufe ≤ intern), vertraulich, aktive Links (nur Verwaltung) */
  rsvp_link_enabled: boolean;
  rsvp_link_available: boolean;
  rsvp_link_confidential: boolean;
  rsvp_link_active: number | null;
};

export type AttendanceSummaryItem = {
  event_id: string;
  attendance_enabled: boolean;
  closed: boolean;
  counts: AttendanceCounts;
  my_rsvp: Rsvp | null;
  my_status: AttendanceStatus | null;
  invited: boolean;
};

export type MyEventItem = {
  event_id: string;
  title: string;
  event_date: string;
  event_end_date: string | null;
  start_time: string | null;
  end_time: string | null;
  location: string | null;
  rsvp: Rsvp | null;
  rsvp_late: boolean;
  status: AttendanceStatus | null;
  reason: AttendanceReason | null;
  deadline_at: string | null;
  can_respond: boolean;
  /** Ansprechperson(en) des Termins; nur gesetzt, wenn nicht mehr geantwortet werden kann (Design 1.18). */
  contact: string | null;
};

/** Antwortstatus einer Anmeldung für die Terminliste (Design 1.18). */
export type AttendanceTaskStatus = "open" | "accepted" | "declined" | "closed";

export type RsvpPayload = { rsvp: Rsvp | null; reason_category?: ReasonCategory | null; reason_note?: string | null };

export type TemplateAttendanceDefaults = {
  attendance_enabled_default: boolean;
  default_invitation_circle_id: string | null;
  rsvp_deadline_hours: number | null;
  /** Eigene Erinnerungszeitpunkte der Vorlage (1.19); null = Vorgabe der Organisation. */
  reminder: { days: number[]; audience: "invited" | "unanswered" | "accepted" | null } | null;
};

/** Zahlen kurz: vor dem Abschluss Zu-/Absagen, danach Anwesende von Eingeladenen. */
export function countsKey(counts: AttendanceCounts, closed: boolean): { key: "closed" | "open"; values: Record<string, number> } {
  if (closed) return { key: "closed", values: { present: counts.present + counts.late, invited: counts.invited } };
  return { key: "open", values: { accepted: counts.accepted, declined: counts.declined, open: counts.open } };
}
