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
  adminTest: "/api/admin/assistant/test",
} as const;

export type AssistantStatus = { available: boolean; reason: string | null; max_question_chars: number };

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
  kind: "answer" | "no_source" | "refused" | "greeting" | "data_later";
  question_id: string | null;
  language: string;
  text: string;
  sources: AssistantSource[];
  target: AssistantTarget | null;
  access: AssistantAccess | null;
  suggestions: AssistantTarget[];
};

export type AssistantStage = { model: string; fallback: string | null; max_tokens: number; weight_in: number; weight_out: number };

export type AdminAssistantOverview = {
  provider: { name: string | null; host: string | null; key_set: boolean; configured: boolean };
  availability: "none" | "pilot" | "all";
  paused: boolean;
  user_per_minute: number;
  max_question_chars: number;
  global_per_minute: number;
  models: { R: AssistantStage; S: AssistantStage };
  updated_at: string | null;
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

export type AssistantTenantSettings = { enabled: boolean; offer_reason: string | null; paused: boolean; provider: string | null };

// Zustand je Dokument: die App-Shell wird bei jedem Seitenwechsel neu gemountet
const STATUS_TTL_MS = 60_000;
let cachedStatus: { at: number; value: AssistantStatus } | null = null;

export async function loadAssistantStatus(force = false): Promise<AssistantStatus> {
  if (!force && cachedStatus && Date.now() - cachedStatus.at < STATUS_TTL_MS) return cachedStatus.value;
  const value = await browserApiFetch<AssistantStatus>(ASSISTANT_API.status);
  cachedStatus = { at: Date.now(), value };
  return value;
}

export function resetAssistantStatusCache(): void {
  cachedStatus = null;
}

export function askAssistant(question: string, area: string, locale: string, signal?: AbortSignal): Promise<AssistantAnswer> {
  return browserApiFetch<AssistantAnswer>(ASSISTANT_API.ask, { method: "POST", body: JSON.stringify({ question, area, locale }), signal });
}

export function sendAssistantFeedback(questionId: string, value: 1 | -1): Promise<void> {
  return browserApiFetch<void>(ASSISTANT_API.feedback, { method: "POST", body: JSON.stringify({ question_id: questionId, value }) });
}

/** Bereich der Seite (erstes Pfadsegment, nie IDs): «/todos?open=…» -> «todos». */
export function pageArea(pathname: string): string {
  const first = pathname.split("/").filter(Boolean)[0] ?? "dashboard";
  const area = first.toLowerCase().replace(/-/g, "_");
  return /^[a-z][a-z_]{0,31}$/.test(area) ? area : "other";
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
