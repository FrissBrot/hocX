import { browserApiFetch } from "@/lib/api/client";
import type { AssistantSourceAnchor } from "@/lib/assistant/source-links";
import { DOCS_PAGES } from "@/lib/docs";
import { getRuntimeConfig } from "@/lib/runtime-config";

/**
 * KI-Assistent A1 (Hilfe zu hocX, 1.16): Typen und Aufrufe. Die Antwort enthält nie Links aus dem
 * Modelltext: Ziele sind Kennungen der Hilfe-Landkarte, Quellen kommen aus der eigenen Doku.
 */
export const ASSISTANT_API = {
  status: "/api/assistant/status",
  ask: "/api/assistant/ask",
  feedback: "/api/assistant/feedback",
  tenant: "/api/assistant/tenant",
  tenantData: "/api/assistant/tenant/data",
  tenantHistory: "/api/assistant/tenant/history",
  tenantImport: "/api/assistant/tenant/import",
  history: "/api/assistant/history",
  myWeek: "/api/assistant/my-week",
  admin: "/api/admin/assistant",
  adminPilot: "/api/admin/assistant/pilot",
  adminCostCap: "/api/admin/assistant/cost-cap",
  adminTest: "/api/admin/assistant/test",
  // B2 (1.17): Pakete, Zuweisungen, Abgleich mit dem Anbieter, CSV
  adminPackages: "/api/admin/assistant/packages",
  adminTenantPackages: "/api/admin/assistant/tenant-packages",
  adminChecksRun: "/api/admin/assistant/checks/run",
  adminChecks: "/api/admin/assistant/checks",
  adminExport: "/api/admin/assistant/export.csv",
} as const;

export type { AssistantStatus } from "@/lib/assistant/status";

export type AssistantTarget = {
  id: string;
  kind: "page" | "setting" | "action";
  route: string;
  title: string;
  hint: string;
  docs: { page: string; anchor: string | null; title: string | null };
};

export type AssistantSource = { page: string; anchor: string | null; title: string; heading: string };

export type AssistantAccess = {
  target: AssistantTarget;
  reason: "permission_missing" | "feature_not_booked";
  permission: string | null;
  permission_label: string | null;
  feature: string | null;
  helpers: string[];
};

/** A2 (1.17): Quelle einer Datenantwort mit Link in die App (`path` relativ, im Frontend geprüft). */
export type AssistantDataSource = {
  id: string; title: string; date: string | null; path: string; area: string;
  /** 1.19: Fundstelle aus dem Quelltext (Block/Feld, wörtlicher Ausschnitt, Seite) - von hocX bestimmt. */
  anchor?: AssistantSourceAnchor | null;
  /** 1.19: relativer Pfad der PDF-Fassung bzw. des PDF-Originals einer Datei (nur wenn die Person sie öffnen darf). */
  pdf?: string | null;
};

/** A2: Antwortstück; `inserted` = Wert, den hocX nach der Antwort statt eines Platzhalters eingesetzt hat. */
export type AssistantSegment = { text: string; inserted: boolean };

/** A2: Zahlen rechnet hocX, nie das Modell. */
export type AssistantNumberCard = {
  id: string;
  tool: "todo_stats" | "attendance_stats" | "stats_overview";
  stand: string | null;
  values: { key: string; value: number }[];
  path: string | null;
};

/** A2: Angebot, dieselbe Frage mit vertraulichen Inhalten zu stellen (Bestätigung je Frage). */
export type AssistantConfidentialOffer = {
  token: string;
  count: number;
  /** Verlauf (1.17): frühere vertrauliche Antworten der Unterhaltung, die nur mit Bestätigung als Kontext mitgehen. */
  context?: number;
  objects: { area: string; title: string; date: string | null }[];
};

export type AssistantDataReason = "platform_off" | "not_in_pilot" | "tenant_disabled" | "permission_missing" | "area_none" | "access_admin_only";

export type AssistantAnswer = {
  kind:
    | "answer" | "no_source" | "refused" | "greeting" | "capabilities" | "data_later" | "data_paused"
    | "data_answer" | "data_off" | "data_no_source" | "data_unfinished"
    /** 1.20: «Meine Woche» (P1, ohne Modell) und Rückfrage «Meinst du …?» (U2). */
    | "my_week" | "clarify"
    /** Verlauf: Quelle beim erneuten Öffnen nicht mehr sichtbar (Stufe, Rechte, gelöscht). */
    | "unavailable";
  question_id: string | null;
  language: string;
  text: string;
  sources: AssistantSource[];
  target: AssistantTarget | null;
  access: AssistantAccess | null;
  suggestions: AssistantTarget[];
  /** B1: fester Hinweis zur Abrechnung, z. B. «Gründlicher» mangels Kontingent nicht möglich. */
  notice?: "deep_quota" | "deep_used" | "deep_offer" | "advice" | null;
  /** 1.19: Tarif von «Gründlicher versuchen» (Stufe L), nur mit notice «deep_offer». */
  deep_tariff?: number | null;
  segments?: AssistantSegment[];
  data_sources?: AssistantDataSource[];
  number_card?: AssistantNumberCard | null;
  /** Abgebuchte «Fragen» für diese Antwort. */
  charged?: number;
  /** Antwort enthält vertrauliche Inhalte (nach Bestätigung je Frage). */
  confidential?: boolean;
  confidential_offer?: AssistantConfidentialOffer | null;
  data_reason?: AssistantDataReason | null;
  /** Verlauf (1.17): Unterhaltung, null ohne Verlauf der Organisation. */
  conversation_id?: string | null;
  /** Frühere vertrauliche Antworten, die nicht als Kontext mitgingen. */
  context_withheld?: number;
  /** 1.19 (QW1): «nichts gefunden» erklärt - nur feste Codes. */
  explain?: { searched: string[]; unavailable: AssistantUnavailableTopic[] } | null;
  /** 1.19 (QW1): «Das kann ich» (Frage «Was kannst du?»). */
  capabilities?: { data: boolean; data_reason: AssistantDataReason | null; available: string[]; unavailable: AssistantUnavailableTopic[] } | null;
  /** 1.19 (QW5): Antwort aus dem anderen Pfad nach «nichts gefunden». */
  fallback?: "help" | "data" | null;
  /** 1.20 (P1): «Meine Woche» - von hocX gelesen, ohne Modell und ohne Kontingent. */
  my_week?: AssistantMyWeek | null;
  /** 1.20 (U2): Gruppen zur Auswahl (feste Codes, «help» = Bedienung). */
  clarify?: string[] | null;
  /** 1.20 (U3/H2): alle Zeilen als Karte von hocX, «Alle anzeigen» öffnet die Liste. */
  list_card?: AssistantListCard | null;
  /** 1.20 (U4): Folgefragen als feste Codes. */
  follow_ups?: string[] | null;
  /** 1.20 (A5): «Person öffnen» statt Kontaktangaben. */
  person_links?: { title: string; path: string }[] | null;
};

export type AssistantListCard = {
  tool: string;
  rows: { title: string; date: string | null; path: string | null }[];
  total: number | null;
  path: string | null;
};

export type AssistantMyWeek = {
  from: string;
  to: string;
  empty: boolean;
  todos: { title: string; due: string; overdue: boolean; path: string }[];
  submissions: { title: string; due: string; count: number; path: string }[];
  invites: { title: string; date: string; deadline: string | null; path: string }[];
  events: { title: string; date: string; time: string | null; location: string | null; path: string }[];
  counts: Record<string, number>;
};

export function loadAssistantMyWeek(): Promise<{ available: boolean; week?: AssistantMyWeek | null }> {
  return browserApiFetch<{ available: boolean; week?: AssistantMyWeek | null }>(ASSISTANT_API.myWeek);
}

/** 1.19: Thema, das der Assistent nicht durchsucht, mit festem Grund. */
export type AssistantUnavailableTopic = { topic: string; reason: string };
export const ASSISTANT_TOPICS = [
  "todos", "protocols", "events", "files", "lists", "stats", "people", "finance", "access", "photos", "submissions", "projects",
  "finance_items", "settings",
] as const;
export const ASSISTANT_TOPIC_REASONS = ["not_yet", "org_off", "no_permission", "admin_only", "data_off"] as const;

/** Verlauf (1.17): eigene Unterhaltungen, nur für die Person selbst. */
export type AssistantConversationSummary = { id: string; title: string; started_at: string; last_at: string; messages: number };
export type AssistantHistoryList = { days: number; conversations: AssistantConversationSummary[] };
export type AssistantConversationDetail = {
  id: string;
  started_at: string;
  last_at: string;
  messages: { at: string; question: string; confidential: boolean; answer: AssistantAnswer }[];
};

export function loadAssistantHistory(): Promise<AssistantHistoryList> {
  return browserApiFetch<AssistantHistoryList>(ASSISTANT_API.history);
}

export function loadAssistantConversation(id: string): Promise<AssistantConversationDetail> {
  return browserApiFetch<AssistantConversationDetail>(`${ASSISTANT_API.history}/${encodeURIComponent(id)}`);
}

export function deleteAssistantConversation(id: string): Promise<void> {
  return browserApiFetch<void>(`${ASSISTANT_API.history}/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function deleteAssistantHistory(): Promise<void> {
  return browserApiFetch<void>(ASSISTANT_API.history, { method: "DELETE" });
}

export type AssistantStage = {
  model: string;
  fallback: string | null;
  max_tokens: number;
  weight_in: number;
  weight_out: number;
  /** B1: abgebuchte «Fragen» je Frage dieser Stufe. */
  tariff: number;
  /** B1: Einkauf in CHF je 1 Mio. Tokens (nur Plattform). */
  price_in: number;
  price_out: number;
};

/** I = Deutung von Importdateien (1.19 I5), Tarif wie eine Datenfrage. */
export const ASSISTANT_STAGES = ["R", "S", "M", "L", "I"] as const;
export type AssistantStageKey = (typeof ASSISTANT_STAGES)[number];

/** B1: Monatskonto je Organisation in der Konsole (gemessene Credits und Einkauf nur hier). */
export type AdminAssistantUsageRow = {
  id: string; name: string; quota: number; used: number; reserved: number; measured: number; cost_chf: number; questions: number; free: number;
  /** 1605: wirksamer Kostendeckel in Rappen (null = keiner) und ob erreicht. */
  cap_rp: number | null; cap_reached: boolean;
  /** B2: Kontingent aus Abo und Paketen, Verbrauch in %, Erlös (anteiliger Paketpreis) und Marge in CHF. */
  plan_quota: number; package_quota: number; percent: number | null; revenue_chf: number; margin_chf: number;
  questions_help: number; questions_data: number; questions_deep: number;
};

/** B2: Paket «Fragen je Monat» (Plattform-Katalog). */
export type AssistantCreditPackage = {
  code: string; name: string; credits: number; price_monthly_rp: number | null; price_yearly_rp: number | null; sort_order: number;
  is_bookable: boolean;
};

/** B2: Ergebnis eines täglichen Abgleichs mit dem Anbieter (nur Zahlen und Modellnamen). */
export type AssistantCheckState = {
  status: "ok" | "attention" | "not_configured" | "error" | "format_unknown";
  checked_at: string | null;
  findings: { type: "deviation" | "missing" | "beta" | "price"; model?: string; stages?: string[]; field?: string; configured?: number;
    provider?: number | null; own_tokens?: number; provider_tokens?: number; deviation_percent?: number }[];
  numbers: { own_tokens?: number; provider_tokens?: number; deviation_percent?: number; from?: string; to?: string; code?: string;
    models_checked?: number; provider_models?: number };
  open: boolean;
  acknowledged_at: string | null;
};

export type AssistantBreakdown = {
  stages: { stage: string; questions: number; tool_calls: number; tool_calls_avg: number; tokens_in: number; tokens_out: number;
    confidential: number }[];
  placeholders: { type: string; count: number }[];
};

export type AdminAssistantTenantPackage = {
  tenant_id: string; tenant_name: string; package_code: string; package_name: string; quantity: number; credits: number;
};

/** 1605: Organisation mit eigenem Kostendeckel (Konsole). */
export type AdminAssistantCostCap = {
  id: string; name: string; cap_rp: number | null; plan_cap_rp: number | null; cost_chf: number; reached: boolean;
};

export type AdminAssistantOverview = {
  provider: { name: string | null; host: string | null; key_set: boolean; configured: boolean };
  availability: "none" | "pilot" | "all";
  /** A2: Freigabe der Datenfragen, nur mit schriftlicher Bestätigung des Anbieters (Datum + Referenz). */
  data_availability: "none" | "pilot" | "all";
  /** 1.19 I5: KI-Deutung von Importdateien, wie Datenfragen nur mit Bestätigung des Anbieters. */
  import_ai_availability?: "none" | "pilot" | "all";
  provider_confirmed_on: string | null;
  provider_confirmed_ref: string | null;
  paused: boolean;
  user_per_minute: number;
  max_question_chars: number;
  global_per_minute: number;
  models: Record<AssistantStageKey, AssistantStage>;
  models_fallback: boolean;
  updated_at: string | null;
  paused_reason: "manual" | "budget" | null;
  help_per_day: number;
  /** Verlauf (1.17): Obergrenze für alle Organisationen. */
  history_max_days: number;
  budget: { month: string; budget_chf: number | null; cost_chf: number; percent: number | null; reached: boolean };
  usage_month: AdminAssistantUsageRow[];
  cost_caps: AdminAssistantCostCap[];
  breakdown_30d: AssistantBreakdown;
  packages: AssistantCreditPackage[];
  requests_open: number;
  checks: { consumptions: AssistantCheckState; models: AssistantCheckState };
  global_data_concurrency: number;
  metrics: {
    tenants_enabled: number; tenants_pilot: number; tenants_with_feature: number; questions_today: number; questions_month: number;
    credits_month: number; tokens_in_month: number; tokens_out_month: number; errors_24h: number; questions_24h: number;
    p50_ms_24h: number; p95_ms_24h: number;
  };
  outcomes_30d: Record<string, number>;
  areas_30d: { area: string; questions: number }[];
  feedback_30d: { up: number; down: number };
  feedback_by_30d?: {
    path: string; outcome: string; stage: string; questions: number; up: number; down: number;
    reasons: Record<AssistantFeedbackReason, number>;
  }[];
  /** 1.20 (Q3): Kennzahlen mit Warnschwelle; (Q4) Fragen je Themen-Code. */
  quality_30d?: {
    data_questions: number; no_source_percent: number | null; deep_percent: number | null; credits_per_answer: number | null;
    avg_ms: number; clarify: number; my_week: number; warn_no_source: boolean; warn_deep: boolean;
  };
  topics_30d?: { topic: string; questions: number; answered: number; no_source: number; down: number }[];
  errors_30d: { code: string; count: number }[];
  daily: { day: string; questions: number; answered: number; no_source: number; errors: number }[];
  tenants: { id: string; name: string; enabled: boolean; pilot: boolean; questions: number; credits: number }[];
};

/** B1: Verbrauch der Organisation in «Fragen» (keine Aufschlüsselung je Person). */
export type AssistantTenantUsage = {
  month: string;
  quota: number;
  used: number;
  reserved: number;
  remaining: number;
  questions: { help: number; data: number; deep: number; free: number };
  history: { month: string; used: number; questions: number; quota: number }[];
  /** 1605: Monatsgrenze der Organisation erreicht - der Assistent pausiert bis Monatsende. */
  limit_reached: boolean;
  /** B2: Zusammensetzung des Kontingents (Abo + gebuchte Pakete). */
  composition: { plan: number; packages: { code: string; name: string; credits: number; quantity: number }[] };
};

export type AssistantTenantSettings = {
  enabled: boolean;
  offer_reason: string | null;
  paused: boolean;
  provider: string | null;
  usage: AssistantTenantUsage;
  tariffs: { S: number; M: number; L: number };
  help_per_day: number;
  /** A2: zweites Opt-in «Fragen zu euren Daten». */
  data: AssistantTenantData;
  /** Verlauf (1.17): Wahl der Organisation (0 = aus) und Obergrenze der Plattform. */
  history: { days: number; max_days: number };
  /** Importe über den Assistenten (1.19 I4): Schalter der Organisation (Standard aus), Ziele. */
  import?: {
    enabled: boolean; targets: string[];
    /** 1.19 I5: «Bei Bedarf mit KI deuten» (Standard aus), Grund falls nicht angeboten, Tarif wie eine Datenfrage. */
    ai_enabled?: boolean; ai_offer_reason?: string | null; ai_tariff?: number;
  };
};

export const ASSISTANT_HISTORY_DAYS = [0, 7, 30] as const;

export const ASSISTANT_DATA_AREAS = ["protocols", "todos", "events", "files"] as const;

export type AssistantTenantData = {
  offer_reason: string | null;
  enabled: boolean;
  areas: string[];
  all_areas: string[];
  confidential: boolean;
  /** Finanzzahlen (1.18): Org-Schalter «Fragen zu Finanzzahlen», nur zusammen mit `confidential`. */
  finance: boolean;
};

// Feste Gründe zu Daumen runter (1.19, QW6) - wie backend service.FEEDBACK_REASONS, nie Freitext
export const ASSISTANT_FEEDBACK_REASONS = ["wrong", "incomplete", "nothing_found", "slow"] as const;
export type AssistantFeedbackReason = (typeof ASSISTANT_FEEDBACK_REASONS)[number];

export function sendAssistantFeedback(questionId: string, value: 1 | -1, reason?: AssistantFeedbackReason): Promise<void> {
  return browserApiFetch<void>(ASSISTANT_API.feedback, {
    method: "POST", body: JSON.stringify({ question_id: questionId, value, ...(reason ? { reason } : {}) }),
  });
}

const KNOWN_DOC_PATHS = new Set<string>(Object.values(DOCS_PAGES));

/** A2: Link in die App nur für eigene, relative Pfade («/…», nie «//…» oder Steuerzeichen). */
export function safeAppPath(path: string | null | undefined): string | null {
  if (!path || !/^\/(?!\/)/.test(path) || /[\u0000-\u001f\u007f\\]/.test(path)) return null;
  return path;
}

/** Adresse einer Doku-Seite aus einer Quelle (nur bekannte Pfade der Benutzerdoku). */
export function docsUrlForPath(page: string, anchor: string | null, domain: string | null | undefined = getRuntimeConfig().docsDomain): string | null {
  const host = domain?.trim().replace(/^https?:\/\//i, "").replace(/\/+$/, "");
  if (!host || !/^benutzer\/[a-z0-9-]+\/$/.test(page)) return null;
  if (!KNOWN_DOC_PATHS.has(page)) return null;
  const hash = anchor && /^[a-z0-9-]+$/.test(anchor) ? `#${anchor}` : "";
  return `https://${host}/${page}${hash}`;
}
