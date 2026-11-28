import { describe, expect, it, vi } from "vitest";

import { createBlockChangesStore } from "@/lib/collab/block-changes-store";

describe("BlockChangesStore", () => {
  it("übernimmt die Liste vom Server und meldet nur echte Änderungen", () => {
    const store = createBlockChangesStore();
    const listener = vi.fn();
    store.subscribe(listener);
    const rows = [{ block_id: "b1", changed_by: "Andrea", changed_at: "2026-11-28T14:32:00Z" }];
    store.replace(rows);
    expect(store.get("b1")).toEqual({ changedBy: "Andrea", changedAt: "2026-11-28T14:32:00Z" });
    const first = store.get("b1");
    store.replace(rows);
    expect(listener).toHaveBeenCalledTimes(1);
    expect(store.get("b1")).toBe(first);
  });

  it("eine eben gesehene Änderung bleibt, bis der Server Neueres liefert", () => {
    const store = createBlockChangesStore();
    store.replace([{ block_id: "b1", changed_by: "Andrea", changed_at: "2026-11-28T14:32:00Z" }]);
    store.note("b1", "Beat", "2026-11-28T14:40:00Z");
    // Abfrage, die vor dem Ereignis gestartet ist, überschreibt es nicht
    store.replace([{ block_id: "b1", changed_by: "Andrea", changed_at: "2026-11-28T14:32:00Z" }]);
    expect(store.get("b1")?.changedBy).toBe("Beat");
    store.note("b1", "Carla", "2026-11-28T14:00:00Z");
    expect(store.get("b1")?.changedBy).toBe("Beat");
    store.replace([{ block_id: "b1", changed_by: null, changed_at: "2026-11-28T15:00:00Z" }]);
    expect(store.get("b1")).toEqual({ changedBy: null, changedAt: "2026-11-28T15:00:00Z" });
  });

  it("entfernt Blöcke, die der Server nicht mehr nennt", () => {
    const store = createBlockChangesStore();
    store.replace([{ block_id: "b1", changed_at: "2026-11-28T14:32:00Z" }, { block_id: "b2", changed_at: "2026-11-28T14:33:00Z" }]);
    store.replace([{ block_id: "b2", changed_at: "2026-11-28T14:33:00Z" }]);
    expect(store.get("b1")).toBeUndefined();
  });
});
