import { ApiError, browserApiBaseUrl } from "@/lib/api/client";
import { clientMessage } from "@/lib/i18n/client-messages";
import type { AssistantAnswer } from "@/lib/assistant/api";

/**
 * KI-Assistent A2 (1.17): Fragen laufen über Server-Sent Events (`POST /api/assistant/ask/stream`).
 * Der Server meldet feste Fortschrittsschritte (`step`), am Ende die Antwort (`result`) oder einen
 * Fehler (`error`, gleich aufgebaut wie ein HTTP-Fehler). Der Parser ist eine reine Funktion,
 * damit er ohne Netz testbar ist.
 */
export const ASSISTANT_STREAM_PATH = "/api/assistant/ask/stream";

export type SseEvent = { event: string; data: string };

export const ASSISTANT_STEP_GROUPS = ["todos", "protocols", "events", "files", "lists", "stats", "submissions", "settings", "search"] as const;
export type AssistantStepGroup = (typeof ASSISTANT_STEP_GROUPS)[number];

export type AssistantStep = {
  step: "routing" | "tool" | "deep" | "answer";
  group: AssistantStepGroup | null;
  count: number | null;
};

/**
 * Zerlegt einen SSE-Datenstrom in Ereignisse. Zustand ist nur der unvollständige Rest; `push` gibt
 * alle vollständigen Ereignisse zurück (getrennt durch eine Leerzeile), `flush` den Rest am Ende.
 * Zeilen mit «:» am Anfang sind Kommentare (Keep-alive), mehrere `data:`-Zeilen werden mit «\n»
 * verbunden, «\r\n» gilt wie «\n».
 */
export function createSseParser() {
  let buffer = "";
  let eventName = "";
  let dataLines: string[] = [];

  function dispatch(out: SseEvent[]) {
    if (dataLines.length > 0) out.push({ event: eventName || "message", data: dataLines.join("\n") });
    eventName = "";
    dataLines = [];
  }

  function line(text: string, out: SseEvent[]) {
    if (text === "") {
      dispatch(out);
      return;
    }
    if (text.startsWith(":")) return;
    const colon = text.indexOf(":");
    const field = colon === -1 ? text : text.slice(0, colon);
    let value = colon === -1 ? "" : text.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") eventName = value;
    else if (field === "data") dataLines.push(value);
  }

  return {
    push(chunk: string): SseEvent[] {
      const out: SseEvent[] = [];
      buffer += chunk;
      // Nur an «\n» trennen und ein «\r» am Zeilenende entfernen: so zerfällt ein «\r\n», das über
      // zwei Blöcke verteilt ankommt, nicht in zwei Zeilen
      const parts = buffer.split("\n");
      buffer = parts.pop() ?? "";
      for (const part of parts) line(part.endsWith("\r") ? part.slice(0, -1) : part, out);
      return out;
    },
    flush(): SseEvent[] {
      const out: SseEvent[] = [];
      if (buffer !== "") line(buffer, out);
      buffer = "";
      dispatch(out);
      return out;
    },
  };
}

/** Alle Ereignisse eines vollständigen Textes (für Tests und kleine Antworten). */
export function parseSse(text: string): SseEvent[] {
  const parser = createSseParser();
  return [...parser.push(text), ...parser.flush()];
}

function errorKind(status: number): ApiError["kind"] {
  if (status === 401 || status === 403) return "auth";
  if (status === 409) return "conflict";
  if (status === 400 || status === 422) return "validation";
  return "backend";
}

/** ApiError aus `{status, detail}` (Stream-Ereignis `error` oder JSON-Body eines HTTP-Fehlers). */
export function streamError(status: number, detail: unknown): ApiError {
  const message = detail && typeof detail === "object" && typeof (detail as { message?: unknown }).message === "string"
    ? (detail as { message: string }).message
    : typeof detail === "string" ? detail : `Request failed with status ${status}`; // i18n-ok: technische Rückfallmeldung, die UI zeigt eigene Texte je Code
  return new ApiError(message, errorKind(status), status, detail);
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

function asStep(value: unknown): AssistantStep | null {
  if (!value || typeof value !== "object") return null;
  const raw = value as { step?: unknown; group?: unknown; count?: unknown };
  if (raw.step !== "routing" && raw.step !== "tool" && raw.step !== "deep" && raw.step !== "answer") return null;
  const group = ASSISTANT_STEP_GROUPS.find((key) => key === raw.group) ?? null;
  const count = typeof raw.count === "number" && Number.isFinite(raw.count) ? raw.count : null;
  return { step: raw.step, group, count };
}

export type AssistantStreamRequest = {
  question: string;
  area: string;
  locale: string;
  confidential_token?: string | null;
  /** 1.19: «Gründlicher versuchen» - die Person hat Stufe L ausdrücklich gewählt (nie automatisch). */
  deep?: boolean;
  /** Verlauf (1.17): Unterhaltung für Folgefragen (nur mit Verlauf der Organisation wirksam). */
  conversation_id?: string | null;
  // 1.19 (A6): im Fenster stehen schon Fragen (ohne Verlauf: Kontext aus dem Kurzgedächtnis des Servers)
  follow_up?: boolean;
  /** 1.20 (U2): gewählte Gruppe aus der Rückfrage «Meinst du …?» (feste Codes). */
  group?: string | null;
  /** 1.20 (S3): geöffnetes Objekt der Seite (nur Art und Kennung). */
  page_object?: AssistantPageObject | null;
};

export type AssistantPageObject = { kind: "protocol" | "event" | "list" | "project"; id: string };

/**
 * Stellt eine Frage über den Stream. `onStep` erhält die Fortschrittsschritte; das Promise endet mit
 * der Antwort oder wirft einen ApiError (auch bei Abbruch über `signal`, dann AbortError).
 */
export async function askAssistantStream(
  request: AssistantStreamRequest,
  options: { signal?: AbortSignal; onStep?: (step: AssistantStep) => void } = {},
): Promise<AssistantAnswer> {
  if (typeof navigator !== "undefined" && !navigator.onLine) throw new ApiError(clientMessage("offline"), "offline");
  let response: Response;
  try {
    response = await fetch(`${browserApiBaseUrl}${ASSISTANT_STREAM_PATH}`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify({ ...request, confidential_token: request.confidential_token ?? null, deep: request.deep ?? false, conversation_id: request.conversation_id ?? null }),
      signal: options.signal,
    });
  } catch (error) {
    if (options.signal?.aborted) throw error;
    throw new ApiError(clientMessage("unreachable"), "backend");
  }

  if (!response.ok || !response.body) {
    const body = parseJson(await response.text()) as { detail?: unknown } | null;
    throw streamError(response.status, body?.detail);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const parser = createSseParser();

  const handle = (events: SseEvent[]): AssistantAnswer | null => {
    for (const item of events) {
      const data = parseJson(item.data);
      if (item.event === "step") {
        const step = asStep(data);
        if (step) options.onStep?.(step);
      } else if (item.event === "result" && data && typeof data === "object") {
        return data as AssistantAnswer;
      } else if (item.event === "error") {
        const payload = (data ?? {}) as { status?: unknown; detail?: unknown };
        throw streamError(typeof payload.status === "number" ? payload.status : 500, payload.detail);
      }
    }
    return null;
  };

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      const answer = handle(parser.push(decoder.decode(value, { stream: true })));
      if (answer) return answer;
    }
    const answer = handle([...parser.push(decoder.decode()), ...parser.flush()]);
    if (answer) return answer;
  } finally {
    reader.releaseLock();
  }
  throw new ApiError(clientMessage("unreachable"), "backend");
}
