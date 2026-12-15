// Abschluss-Check eines Protokolls (hocX 1.18, Backend: app/api/routes/protocol_close_check.py).
// Format ein für alle Stufen; die KI-Stufe (D3) ergänzt später nur Felder (source, prefill.ai_fields).

import { ApiError, browserApiFetch } from "@/lib/api/client";
import { loadUiPreference, saveUiPreference } from "@/lib/ui-preferences";

export type CheckGroup = "incomplete" | "suggestion";
export type CheckAction =
  | "create_todo" | "link_event" | "create_event" | "raise_classification" | "open_block" | "open_todo" | "open_event"
  | "choose_reading_circle" | "none";

export type CloseCheckFinding = {
  key: string;
  rule: string;
  group: CheckGroup;
  /** «hint» = leiser Hinweis (Vertrauliches), «notice» = normal */
  level: "notice" | "hint";
  /** «collapsed» = Regel im Modus «leise»: nur in der eingeklappten Gruppe */
  presentation: "normal" | "collapsed";
  block_id: string | null;
  element_id: string | null;
  object_ref: { type: string; id: string } | null;
  excerpt: string;
  reason: { code: string; params: Record<string, unknown> };
  action: { type: CheckAction; prefill: Record<string, unknown> };
  confidence: number;
  /** local | ai | both (ai und both erst mit der KI-Stufe) */
  source: string;
  content_hash: string;
};

export type CloseCheckDecided = {
  key: string;
  rule: string;
  excerpt: string;
  decision: "ignored" | "accepted";
  decided_by: { id?: string; name?: string } | string | null;
  decided_at: string | null;
  content_hash: string;
};

export type CloseCheckResult = {
  protocol_id: string;
  checked_at: string;
  findings: CloseCheckFinding[];
  decided: CloseCheckDecided[];
  ignored_count: number;
  counts: { incomplete: number; suggestion: number };
};

/** Höchstens so viele Karten sind offen sichtbar (Konzept §8), der Rest steht hinter «weitere n anzeigen». */
export const MAX_VISIBLE_CARDS = 5;

const base = (protocolId: string) => `/api/protocols/${protocolId}/close-check`;

export async function runCloseCheck(protocolId: string): Promise<CloseCheckResult> {
  const result = await browserApiFetch<CloseCheckResult>(base(protocolId), { method: "POST" });
  // Unerwartete Antwort wie ein Fehler behandeln: der Check blockiert nie und fehlt dann einfach
  if (!result || !Array.isArray(result.findings) || !Array.isArray(result.decided)) throw new Error("invalid close-check response"); // i18n-ok: interner Abbruch
  return result;
}

export function saveDecision(protocolId: string, finding: Pick<CloseCheckFinding, "key" | "content_hash">, decision: "ignored" | "accepted") {
  return browserApiFetch<{ key: string; decision: string }>(`${base(protocolId)}/decisions`, {
    method: "POST",
    body: JSON.stringify({ key: finding.key, content_hash: finding.content_hash, decision }),
  });
}

export function undoDecision(protocolId: string, key: string) {
  return browserApiFetch<void>(`${base(protocolId)}/decisions/${encodeURIComponent(key)}`, { method: "DELETE" });
}

/** Kein Recht, Protokoll unbekannt oder schon abgeschlossen: der Check wird dann gar nicht gezeigt. */
export function isUnavailable(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 403 || error.status === 404 || error.status === 409);
}

/** Karten nach Gruppe; «leise» Hinweise (presentation collapsed) kommen ans Ende der Gruppe. */
export function splitFindings(findings: readonly CloseCheckFinding[]): { incomplete: CloseCheckFinding[]; suggestion: CloseCheckFinding[] } {
  const order = (item: CloseCheckFinding) => (item.presentation === "collapsed" ? 2 : item.level === "hint" ? 1 : 0);
  const sorted = [...findings].sort((a, b) => order(a) - order(b));
  return { incomplete: sorted.filter((item) => item.group === "incomplete"), suggestion: sorted.filter((item) => item.group === "suggestion") };
}

/** Erste n Karten über beide Gruppen (Unvollständig zuerst); der Rest ist «weitere». */
export function limitFindings(findings: readonly CloseCheckFinding[], expanded: boolean): { shown: CloseCheckFinding[]; hidden: number } {
  const { incomplete, suggestion } = splitFindings(findings);
  const all = [...incomplete, ...suggestion];
  if (expanded || all.length <= MAX_VISIBLE_CARDS) return { shown: all, hidden: 0 };
  return { shown: all.slice(0, MAX_VISIBLE_CARDS), hidden: all.length - MAX_VISIBLE_CARDS };
}

// ── «Diese Art nicht mehr vorschlagen» (je Person, UI-Einstellung close_check.muted) ─────────

export async function loadMuted(): Promise<string[]> {
  const value = (await loadUiPreference("close_check.muted")) as { rules?: unknown } | undefined;
  return Array.isArray(value?.rules) ? value.rules.filter((rule): rule is string => typeof rule === "string") : [];
}

export async function saveMuted(rules: string[]): Promise<void> {
  await saveUiPreference("close_check.muted", { rules });
}
