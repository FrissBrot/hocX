import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";
import { displayConflictValue, expectedFor, saveWithConflictChoice, versionConflictOf } from "@/lib/collab/field-conflict";

function conflict(fields: string[], current: Record<string, unknown>, changedBy: string | null = "Andrea") {
  return new ApiError("Inzwischen von jemand anderem geändert", "conflict", 409, { code: "version_conflict", fields, current, changed_by: changedBy });
}

describe("versionConflictOf", () => {
  it("erkennt nur 409 version_conflict", () => {
    expect(versionConflictOf(conflict(["task"], { task: "B" }))).toEqual({ fields: ["task"], current: { task: "B" }, changedBy: "Andrea" });
    expect(versionConflictOf(new ApiError("x", "conflict", 409, { code: "config_conflict" }))).toBeNull();
    expect(versionConflictOf(new ApiError("x", "conflict", 409, "Wird gerade von Andrea bearbeitet"))).toBeNull();
    expect(versionConflictOf(new Error("x"))).toBeNull();
  });
});

describe("expectedFor", () => {
  it("nimmt nur die geänderten, bekannten Felder", () => {
    expect(expectedFor({ task: "A", tags: ["x"], due_date: undefined }, { task: "B", due_date: "2026-12-01", unbekannt: 1 })).toEqual({ task: "A", due_date: null });
    expect(expectedFor(null, { task: "B" })).toEqual({});
  });
});

describe("saveWithConflictChoice", () => {
  it("speichert ohne Rückfrage, wenn nichts strittig ist", async () => {
    const send = vi.fn().mockResolvedValue({ task: "B" });
    const ask = vi.fn();
    const result = await saveWithConflictChoice({ patch: { task: "B" }, expected: { task: "A" }, send, ask });
    expect(result).toEqual({ outcome: "saved", value: { task: "B" } });
    expect(ask).not.toHaveBeenCalled();
  });

  it("«Meine übernehmen» sendet noch einmal auf dem Serverstand", async () => {
    const send = vi.fn().mockRejectedValueOnce(conflict(["task"], { task: "Fremd", tags: [] })).mockResolvedValueOnce({ task: "Meins" });
    const result = await saveWithConflictChoice({ patch: { task: "Meins" }, expected: { task: "Alt" }, send, ask: async () => "mine" });
    expect(send).toHaveBeenLastCalledWith({ task: "Meins" }, { task: "Fremd" });
    expect(result).toEqual({ outcome: "saved", value: { task: "Meins" } });
  });

  it("«Fassung behalten» lässt das strittige Feld weg und speichert die übrigen", async () => {
    const send = vi.fn().mockRejectedValueOnce(conflict(["task"], { task: "Fremd", due_date: null })).mockResolvedValueOnce({ task: "Fremd", due_date: "2026-12-01" });
    const result = await saveWithConflictChoice({
      patch: { task: "Meins", due_date: "2026-12-01" },
      expected: { task: "Alt", due_date: null },
      send,
      ask: async () => "theirs",
    });
    expect(send).toHaveBeenLastCalledWith({ due_date: "2026-12-01" }, { due_date: null });
    expect(result).toEqual({ outcome: "kept_theirs", value: { task: "Fremd", due_date: "2026-12-01" }, current: { task: "Fremd", due_date: null } });
  });

  it("«Fassung behalten» ohne übrige Felder sendet nichts mehr", async () => {
    const send = vi.fn().mockRejectedValueOnce(conflict(["task"], { task: "Fremd" }));
    const result = await saveWithConflictChoice({ patch: { task: "Meins" }, expected: { task: "Alt" }, send, ask: async () => "theirs" });
    expect(send).toHaveBeenCalledTimes(1);
    expect(result).toEqual({ outcome: "kept_theirs", value: null, current: { task: "Fremd" } });
  });

  it("reicht andere Fehler weiter und fragt nicht endlos", async () => {
    await expect(saveWithConflictChoice({ patch: { a: 1 }, expected: {}, send: () => Promise.reject(new Error("kaputt")), ask: async () => "mine" })).rejects.toThrow("kaputt");
    const send = vi.fn().mockRejectedValue(conflict(["a"], { a: 2 }));
    const ask = vi.fn().mockResolvedValue("mine");
    await expect(saveWithConflictChoice({ patch: { a: 1 }, expected: { a: 0 }, send, ask, maxRounds: 2 })).rejects.toBeInstanceOf(ApiError);
    expect(ask).toHaveBeenCalledTimes(2);
  });
});

describe("displayConflictValue", () => {
  it("zeigt Text, Zahlen und Wahrheitswerte, aber keine IDs oder Objekte", () => {
    expect(displayConflictValue("  Kasse\n prüfen ")).toBe("Kasse prüfen");
    expect(displayConflictValue(null)).toBe("");
    expect(displayConflictValue(3)).toBe("3");
    expect(displayConflictValue("0190a000-0000-7000-8000-00000000000a")).toBeNull();
    expect(displayConflictValue(["a"])).toBeNull();
    expect(displayConflictValue("x".repeat(200))?.length).toBe(158);
  });
});
