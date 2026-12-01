// Verzeichnis der Datenschutzverletzungen (Plattform-Admin, 1.10): Codes, Typen und reine Hilfen.
// Codes spiegeln die CHECKs der Migration 0431 und die Literale in admin_privacy_breaches.py.

export const BREACH_STATUSES = ["suspected", "confirmed", "contained", "closed", "dismissed"] as const;
export const BREACH_FILTERS = ["all", "open", ...BREACH_STATUSES] as const;
export const BREACH_SOURCES = ["monitoring", "security_incident", "tenant", "data_subject", "subprocessor", "third_party", "internal", "other"] as const;
export const BREACH_TYPES = ["confidentiality", "integrity", "availability"] as const;
export const BREACH_ROLES = ["processor", "controller", "both"] as const;
export const BREACH_CATEGORIES = [
  "master_data", "contact", "protocol_content", "financial", "photos_location", "submissions", "credentials", "operator_customer", "other",
] as const;
export const BREACH_SENSITIVE = ["unknown", "yes", "no"] as const;
export const BREACH_RISKS = ["unknown", "none", "low", "medium", "high"] as const;
export const BREACH_AUTHORITY = ["open", "not_required", "notified"] as const;
export const BREACH_SUBJECTS = ["open", "not_required", "tenant", "notified"] as const;

export type BreachStatus = (typeof BREACH_STATUSES)[number];
export type BreachFilter = (typeof BREACH_FILTERS)[number];

export type BreachSummary = {
  id: string;
  reference: string;
  title: string;
  status: BreachStatus;
  discovered_at: string;
  deadline_at: string;
  operator_role: string;
  risk_level: string;
  authority_status: string;
  tenants: number;
  tenants_notified: number;
  overdue: boolean;
  closed_at: string | null;
  updated_at: string;
};

export type BreachTenant = {
  id: number;
  tenant_id: string | null;
  tenant_name: string;
  persons_estimate: number | null;
  notified_at: string | null;
  notified_recipients: number | null;
};

export type Breach = BreachSummary & {
  occurred_from: string | null;
  occurred_until: string | null;
  detection_source: string;
  detection_note: string | null;
  nature: string | null;
  breach_types: string[];
  data_categories: string[];
  sensitive_data: string;
  persons_estimate: number | null;
  records_estimate: number | null;
  cause: string | null;
  risk_assessment: string | null;
  immediate_measures: string | null;
  preventive_measures: string | null;
  authority_name: string | null;
  authority_notified_at: string | null;
  authority_note: string | null;
  subjects_status: string;
  subjects_notified_at: string | null;
  subjects_note: string | null;
  evidence_ref: string | null;
  responsible: string | null;
  created_at: string;
  retention_years: number;
  affected_tenants: BreachTenant[];
};

export type BreachList = {
  items: BreachSummary[];
  total: number;
  offset: number;
  limit: number;
  counts: { total: number; open: number; overdue: number; this_year: number };
};

export function isBreachFilter(value: string | null): value is BreachFilter {
  return value !== null && (BREACH_FILTERS as readonly string[]).includes(value);
}

/** Öffentliche ID aus der URL (?breach=): nur UUIDs, sonst null. */
export function parseBreachId(value: string | null): string | null {
  return value && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value) ? value.toLowerCase() : null;
}

function pad(value: number) {
  return String(value).padStart(2, "0");
}

/** ISO-Zeitpunkt → Datum (JJJJ-MM-TT) und Uhrzeit (HH:MM) in der Ortszeit des Browsers. */
export function splitDateTime(iso: string | null): { date: string; time: string } {
  if (!iso) return { date: "", time: "" };
  const value = new Date(iso);
  if (Number.isNaN(value.getTime())) return { date: "", time: "" };
  return {
    date: `${value.getFullYear()}-${pad(value.getMonth() + 1)}-${pad(value.getDate())}`,
    time: `${pad(value.getHours())}:${pad(value.getMinutes())}`,
  };
}

/** Datum + Uhrzeit (Ortszeit) → ISO mit Zeitzone; ohne Datum null, ohne Uhrzeit 00:00. */
export function joinDateTime(date: string, time: string): string | null {
  if (!date) return null;
  const [year, month, day] = date.split("-").map(Number);
  const [hours, minutes] = (time || "00:00").split(":").map(Number);
  const value = new Date(year, (month ?? 1) - 1, day ?? 1, hours ?? 0, minutes ?? 0);
  return Number.isNaN(value.getTime()) ? null : value.toISOString();
}

export function isClosed(status: string) {
  return status === "closed" || status === "dismissed";
}

export function breachStatusVariant(status: string): "success" | "warning" | "danger" | "info" | "neutral" {
  if (status === "suspected") return "warning";
  if (status === "confirmed") return "danger";
  if (status === "contained") return "info";
  if (status === "closed") return "success";
  return "neutral";
}
