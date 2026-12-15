import { browserApiFetch } from "@/lib/api/client";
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
  admin: "/api/admin/assistant",
  adminPilot: "/api/admin/assistant/pilot",
  adminCostCap: "/api/admin/assistant/cost-cap",
  adminTest: "/api/admin/assistant/test",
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

export type AssistantAnswer = {
  kind: "answer" | "no_source" | "refused" | "greeting" | "data_later" | "data_paused";
  question_id: string | null;
  language: string;
  text: string;
  sources: AssistantSource[];
  target: AssistantTarget | null;
  access: AssistantAccess | null;
  suggestions: AssistantTarget[];
  /** B1: fester Hinweis zur Abrechnung, z. B. «Gründlicher» mangels Kontingent nicht möglich. */
  notice?: "deep_quota" | null;
};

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

export const ASSISTANT_STAGES = ["R", "S", "M", "L"] as const;
export type AssistantStageKey = (typeof ASSISTANT_STAGES)[number];

/** B1: Monatskonto je Organisation in der Konsole (gemessene Credits und Einkauf nur hier). */
export type AdminAssistantUsageRow = {
  id: string; name: string; quota: number; used: number; reserved: number; measured: number; cost_chf: number; questions: number; free: number;
  /** 1605: wirksamer Kostendeckel in Rappen (null = keiner) und ob erreicht. */
  cap_rp: number | null; cap_reached: boolean;
};

/** 1605: Organisation mit eigenem Kostendeckel (Konsole). */
export type AdminAssistantCostCap = {
  id: string; name: string; cap_rp: number | null; plan_cap_rp: number | null; cost_chf: number; reached: boolean;
};

export type AdminAssistantOverview = {
  provider: { name: string | null; host: string | null; key_set: boolean; configured: boolean };
  availability: "none" | "pilot" | "all";
  paused: boolean;
  user_per_minute: number;
  max_question_chars: number;
  global_per_minute: number;
  models: Record<AssistantStageKey, AssistantStage>;
  models_fallback: boolean;
  updated_at: string | null;
  paused_reason: "manual" | "budget" | null;
  help_per_day: number;
  budget: { month: string; budget_chf: number | null; cost_chf: number; percent: number | null; reached: boolean };
  usage_month: AdminAssistantUsageRow[];
  cost_caps: AdminAssistantCostCap[];
  metrics: {
    tenants_enabled: number; tenants_pilot: number; tenants_with_feature: number; questions_today: number; questions_month: number;
    credits_month: number; tokens_in_month: number; tokens_out_month: number; errors_24h: number; questions_24h: number;
    p50_ms_24h: number; p95_ms_24h: number;
  };
  outcomes_30d: Record<string, number>;
  areas_30d: { area: string; questions: number }[];
  feedback_30d: { up: number; down: number };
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
  history: { month: string; used: number; questions: number }[];
  /** 1605: Monatsgrenze der Organisation erreicht - der Assistent pausiert bis Monatsende. */
  limit_reached: boolean;
};

export type AssistantTenantSettings = {
  enabled: boolean;
  offer_reason: string | null;
  paused: boolean;
  provider: string | null;
  usage: AssistantTenantUsage;
  tariffs: { S: number; M: number; L: number };
  help_per_day: number;
};

export function askAssistant(question: string, area: string, locale: string, signal?: AbortSignal): Promise<AssistantAnswer> {
  return browserApiFetch<AssistantAnswer>(ASSISTANT_API.ask, { method: "POST", body: JSON.stringify({ question, area, locale }), signal });
}

export function sendAssistantFeedback(questionId: string, value: 1 | -1): Promise<void> {
  return browserApiFetch<void>(ASSISTANT_API.feedback, { method: "POST", body: JSON.stringify({ question_id: questionId, value }) });
}

const KNOWN_DOC_PATHS = new Set<string>(Object.values(DOCS_PAGES));

/** Adresse einer Doku-Seite aus einer Quelle (nur bekannte Pfade der Benutzerdoku). */
export function docsUrlForPath(page: string, anchor: string | null, domain: string | null | undefined = getRuntimeConfig().docsDomain): string | null {
  const host = domain?.trim().replace(/^https?:\/\//i, "").replace(/\/+$/, "");
  if (!host || !/^benutzer\/[a-z0-9-]+\/$/.test(page)) return null;
  if (!KNOWN_DOC_PATHS.has(page)) return null;
  const hash = anchor && /^[a-z0-9-]+$/.test(anchor) ? `#${anchor}` : "";
  return `https://${host}/${page}${hash}`;
}
