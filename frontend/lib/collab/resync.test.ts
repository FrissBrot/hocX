import { describe, expect, it, vi } from "vitest";

import { mergeServerElements } from "@/lib/collab/merge-elements";
import { createResync, type ResyncSteps } from "@/lib/collab/resync";
import { createRevisionTracker } from "@/lib/collab/revision-tracker";
import type { ProtocolElement } from "@/types/api";

type Block = ProtocolElement["blocks"][number];
type Todo = { id: string; task: string };
type Image = { id: string };

function block(id: string, type: string, text = ""): Block {
  return { id, element_type_code: type, text_content: text, configuration_snapshot_json: {}, config_version: 1 } as Block;
}
function element(id: string, blocks: Block[]): ProtocolElement {
  return { id, sort_index: 1, section_name_snapshot: id, blocks } as ProtocolElement;
}

/** Editor-Zustand im Kleinen: das, was der Desktop-Editor beim Nachladen anfasst. */
function editor(server: { head: () => Record<string, unknown>; elements: () => ProtocolElement[] }) {
  const log: string[] = [];
  const state = {
    elements: [element("e1", [block("text-1", "text", "alt"), block("todo-1", "todo"), block("img-1", "image")])],
    drafts: { "text-1": "alt" } as Record<string, string>,
    baseline: { "text-1": "alt" } as Record<string, string>,
    todos: { "todo-1": [] } as Record<string, Todo[]>,
    images: { "img-1": [] } as Record<string, Image[]>,
    status: "geplant",
    notes: "",
    synced: [] as number[],
  };
  const steps: ResyncSteps<ProtocolElement, Todo, Image> = {
    beginResync: () => log.push("begin"),
    markSynced: (revision) => {
      log.push(`synced:${revision}`);
      state.synced.push(revision);
    },
    fetchHead: async () => {
      log.push("head");
      return server.head();
    },
    fetchElements: async () => {
      log.push("elements");
      return server.elements();
    },
    applyElements: (fresh) => {
      const merged = mergeServerElements(state.elements, fresh, {
        keepText: (blockId, localText) => state.drafts[blockId] !== undefined && state.drafts[blockId] !== (state.baseline[blockId] ?? localText),
        keepConfig: () => false,
      });
      for (const [blockId, text] of merged.textUpdates) {
        state.drafts[blockId] = text;
        state.baseline[blockId] = text;
      }
      state.elements = merged.elements;
      return merged.elements;
    },
    listBlocks: (elements) => {
      const blocks = elements.flatMap((item) => item.blocks);
      return {
        todos: blocks.filter((item) => item.element_type_code === "todo").map((item) => item.id),
        images: blocks.filter((item) => item.id in state.images).map((item) => item.id),
      };
    },
    fetchTodos: async (blockId) => {
      log.push(`todos:${blockId}`);
      return [{ id: "t-1", task: "Grill holen" }];
    },
    fetchImages: async (blockId) => {
      log.push(`images:${blockId}`);
      return [{ id: "i-1" }];
    },
    applyLists: (todos, images) => {
      state.todos = { ...state.todos, ...todos };
      state.images = { ...state.images, ...images };
    },
    applyHead: (head) => {
      if (head.status) state.status = head.status;
      state.notes = head.session_notes ?? "";
    },
  };
  return { state, steps, log };
}

describe("Nachladen im Desktop-Editor (Collaboration-Audit F-03)", () => {
  it("lädt zuerst die Revision, dann den Inhalt, und meldet erst am Ende den Abgleich", async () => {
    const { state, steps, log } = editor({
      head: () => ({ revision: 12, status: "durchgeführt", session_notes: "Notiz von Andrea" }),
      elements: () => [element("e1", [block("text-1", "text", "neu von Andrea"), block("todo-1", "todo"), block("img-1", "image")])],
    });
    await createResync(steps)();

    expect(log).toEqual(["begin", "head", "elements", "todos:todo-1", "images:img-1", "synced:12"]);
    expect(state.drafts["text-1"]).toBe("neu von Andrea");
    expect(state.baseline["text-1"]).toBe("neu von Andrea");
    expect(state.todos["todo-1"]).toEqual([{ id: "t-1", task: "Grill holen" }]);
    expect(state.images["img-1"]).toEqual([{ id: "i-1" }]);
    expect(state.status).toBe("durchgeführt");
    expect(state.notes).toBe("Notiz von Andrea");
  });

  it("behält den eigenen, noch nicht gespeicherten Text und übernimmt die übrigen Blöcke (Entscheid 3)", async () => {
    const { state, steps } = editor({
      head: () => ({ revision: 12 }),
      elements: () => [element("e1", [block("text-1", "text", "fremd"), block("text-2", "text", "neuer Block"), block("todo-1", "todo")])],
    });
    state.drafts["text-1"] = "tippe gerade";
    await createResync(steps)();

    expect(state.drafts["text-1"]).toBe("tippe gerade");
    // Baseline bleibt der alte Serverstand: das Speichern meldet danach den Konflikt (409)
    expect(state.baseline["text-1"]).toBe("alt");
    expect(state.elements[0].blocks.find((item) => item.id === "text-1")?.text_content).toBe("alt");
    expect(state.drafts["text-2"]).toBe("neuer Block");
    expect(state.elements[0].blocks.map((item) => item.id)).toEqual(["text-1", "text-2", "todo-1"]);
  });

  it("meldet nach einem Fehler nichts als abgeglichen und versucht es beim nächsten Anstoss wieder", async () => {
    let fail = true;
    const { state, steps } = editor({
      head: () => ({ revision: 12 }),
      elements: () => {
        if (fail) throw new Error("offline");
        return [element("e1", [block("text-1", "text", "neu")])];
      },
    });
    const resync = createResync(steps);
    await resync();
    expect(state.synced).toEqual([]);
    expect(state.drafts["text-1"]).toBe("alt");

    fail = false;
    await resync();
    expect(state.synced).toEqual([12]);
    expect(state.drafts["text-1"]).toBe("neu");
  });

  it("hängt bei mehreren Anstössen während des Nachladens genau einen weiteren Durchgang an", async () => {
    let release: () => void = () => {};
    let headCalls = 0;
    const { steps } = editor({ head: () => ({ revision: 12 + headCalls }), elements: () => [] });
    const fetchHead = steps.fetchHead;
    steps.fetchHead = async () => {
      headCalls += 1;
      if (headCalls === 1) await new Promise<void>((resolve) => { release = resolve; });
      return fetchHead();
    };
    const resync = createResync(steps);
    const first = resync();
    void resync();
    void resync();
    release();
    await first;
    expect(headCalls).toBe(2);
  });

  it("schliesst mit dem Revisionszähler: Lücke -> Nachladen -> wieder auf Stand, ohne erneuten Anstoss", async () => {
    vi.useFakeTimers();
    try {
      const onResync = vi.fn();
      const tracker = createRevisionTracker({ initial: 5, onResync });
      const { steps } = editor({ head: () => ({ revision: 8 }), elements: () => [] });
      const resync = createResync({ ...steps, beginResync: tracker.beginResync, markSynced: tracker.markSynced });
      onResync.mockImplementation(() => void resync());

      tracker.observeEvent(8, "block-a"); // 6 und 7 fehlen
      await vi.advanceTimersByTimeAsync(3000);
      expect(onResync).toHaveBeenCalledTimes(1);
      expect(tracker.known()).toBe(8);
      await vi.advanceTimersByTimeAsync(60_000);
      expect(onResync).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });
});
