import { browserApiFetch } from "@/lib/api/client";

/**
 * Teil des KI-Assistenten, den die App-Shell auf jeder Seite braucht (klein halten: der Rest liegt
 * in lib/assistant/api.ts und wird nur mit der Schublade geladen).
 */
/** Monatskontingent der Organisation für die Anzeige im Dock (nur Zahlen). */
export type AssistantQuota = {
  quota: number;
  remaining: number;
  limit_reached: boolean;
  /** Tarif einer Hilfe-Frage: darunter ist das Kontingent für Datenfragen leer. */
  help_tariff: number;
  /** Die Person darf Pakete anfragen (Einstellungen verwalten). */
  can_request_package: boolean;
};

export type AssistantStatus = {
  available: boolean;
  reason: string | null;
  max_question_chars: number;
  /** A2 (1.17): die Person kann Fragen zu Daten der Organisation stellen. */
  data_available?: boolean;
  /** A2: die Organisation erlaubt vertrauliche Inhalte mit Bestätigung je Frage. */
  data_confidential?: boolean;
  tariffs?: { S: number; M: number; L: number };
  /** Verlauf (1.17): wirksame Frist in Tagen, 0 = kein Verlauf. */
  history_days?: number;
  /** Monatskontingent der Organisation (nur Zahlen; null ohne Zugang). */
  quota?: AssistantQuota | null;
  /** Importe über den Assistenten (1.19 I4): Datei/Text → lokaler Vorschlag; Ziele «events», seit 1.20 «members». */
  import_available?: boolean;
  import_targets?: string[];
  /** 1.19 I5: KI-Deutung von Importen für diese Person möglich (Angebot je Datei in der Deutung). */
  import_ai_available?: boolean;
};

const STATUS_PATH = "/api/assistant/status";

// Zustand je Dokument: die App-Shell wird bei jedem Seitenwechsel neu gemountet
const STATUS_TTL_MS = 60_000;
let cachedStatus: { at: number; value: AssistantStatus } | null = null;

export async function loadAssistantStatus(force = false): Promise<AssistantStatus> {
  if (!force && cachedStatus && Date.now() - cachedStatus.at < STATUS_TTL_MS) return cachedStatus.value;
  const value = await browserApiFetch<AssistantStatus>(STATUS_PATH);
  cachedStatus = { at: Date.now(), value };
  return value;
}

export function resetAssistantStatusCache(): void {
  cachedStatus = null;
}

/** Bereich der Seite (erstes Pfadsegment, nie IDs): «/todos?open=…» -> «todos». */
export function pageArea(pathname: string): string {
  const first = pathname.split("/").filter(Boolean)[0] ?? "dashboard";
  const area = first.toLowerCase().replace(/-/g, "_");
  return /^[a-z][a-z_]{0,31}$/.test(area) ? area : "other";
}

