import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";
import { safeAppPath } from "@/lib/assistant/api";
import { askAssistantStream, createSseParser, parseSse } from "@/lib/assistant/stream";

describe("SSE-Parser des Assistenten", () => {
  it("liest Ereignisse mit Typ und JSON-Daten", () => {
    const events = parseSse('event: step\ndata: {"step":"routing","group":null,"count":null}\n\nevent: result\ndata: {"kind":"answer"}\n\n');
    expect(events).toEqual([
      { event: "step", data: '{"step":"routing","group":null,"count":null}' },
      { event: "result", data: '{"kind":"answer"}' },
    ]);
  });

  it("setzt über Blockgrenzen zerteilte Ereignisse zusammen, auch mit \\r\\n", () => {
    const parser = createSseParser();
    expect(parser.push("event: st")).toEqual([]);
    expect(parser.push('ep\r\ndata: {"step":"tool",')).toEqual([]);
    expect(parser.push('"group":"todos","count":24}\r')).toEqual([]);
    expect(parser.push("\n\r\n")).toEqual([{ event: "step", data: '{"step":"tool","group":"todos","count":24}' }]);
  });

  it("überspringt Kommentare, verbindet mehrere data-Zeilen und liefert den Rest beim Abschluss", () => {
    const parser = createSseParser();
    expect(parser.push(": keep-alive\n\ndata: a\ndata: b\n")).toEqual([]);
    expect(parser.flush()).toEqual([{ event: "message", data: "a\nb" }]);
  });
});

describe("safeAppPath", () => {
  it("lässt nur eigene, relative Pfade zu", () => {
    expect(safeAppPath("/todos?open=abc")).toBe("/todos?open=abc");
    expect(safeAppPath("//evil.example")).toBeNull();
    expect(safeAppPath("https://evil.example")).toBeNull();
    expect(safeAppPath("/\\evil")).toBeNull();
    expect(safeAppPath(null)).toBeNull();
  });
});

function streamResponse(chunks: string[], init: ResponseInit = { status: 200 }) {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
  return new Response(body, { ...init, headers: { "Content-Type": "text/event-stream" } });
}

describe("askAssistantStream", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("meldet Schritte und liefert die Antwort", async () => {
    const fetchMock = vi.fn().mockResolvedValue(streamResponse([
      'event: step\ndata: {"step":"tool","group":"todos","count":3}\n\n',
      'event: result\ndata: {"kind":"data_answer","text":"x"}\n\n',
    ]));
    vi.stubGlobal("fetch", fetchMock);
    const steps: unknown[] = [];
    const answer = await askAssistantStream({ question: "q", area: "todos", locale: "de" }, { onStep: (step) => steps.push(step) });
    expect(answer.kind).toBe("data_answer");
    expect(steps).toEqual([{ step: "tool", group: "todos", count: 3 }]);
    const [, init] = fetchMock.mock.calls[0];
    expect(JSON.parse(init.body)).toEqual({ question: "q", area: "todos", locale: "de", confidential_token: null, deep: false, conversation_id: null });
    expect(init.headers.Accept).toBe("text/event-stream");
  });

  it("wirft ein error-Ereignis als ApiError mit Status und Detail", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(streamResponse([
      'event: error\ndata: {"status":403,"detail":{"code":"assistant_confidential_invalid","message":"m","params":{}}}\n\n',
    ])));
    const error = await askAssistantStream({ question: "q", area: "x", locale: "de", confidential_token: "t" }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(403);
    expect(((error as ApiError).detail as { code: string }).code).toBe("assistant_confidential_invalid");
  });

  it("behandelt einen HTTP-Fehler vor dem Stream wie ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: { code: "assistant_busy", message: "m" } }), { status: 429 })));
    const error = await askAssistantStream({ question: "q", area: "x", locale: "de" }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(429);
  });
});
