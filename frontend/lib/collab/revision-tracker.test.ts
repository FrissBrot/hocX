import { describe, expect, it, vi } from "vitest";

import { createRevisionTracker, type ResyncReason } from "./revision-tracker";

function setup(initial: number | null = 5) {
  vi.useFakeTimers();
  const reasons: ResyncReason[] = [];
  const tracker = createRevisionTracker({ initial, onResync: (reason) => reasons.push(reason), gapMs: 1000 });
  return { tracker, reasons };
}

describe("createRevisionTracker (Collaboration-Audit F-03)", () => {
  it("advances without resync when events arrive in order", () => {
    const { tracker, reasons } = setup();
    expect(tracker.observeEvent(6, "block-a")).toBe(true);
    expect(tracker.observeEvent(7, "block-b")).toBe(true);
    vi.advanceTimersByTime(5000);
    expect(tracker.known()).toBe(7);
    expect(reasons).toEqual([]);
  });

  it("tolerates out-of-order delivery within the wait time", () => {
    const { tracker, reasons } = setup();
    tracker.observeEvent(7, "block-b");
    vi.advanceTimersByTime(500);
    tracker.observeEvent(6, "block-a");
    vi.advanceTimersByTime(5000);
    expect(tracker.known()).toBe(7);
    expect(reasons).toEqual([]);
  });

  it("asks for a resync when a revision stays missing", () => {
    const { tracker, reasons } = setup();
    tracker.observeEvent(7, "block-b");
    vi.advanceTimersByTime(999);
    expect(reasons).toEqual([]);
    vi.advanceTimersByTime(2);
    expect(reasons).toEqual(["gap"]);
  });

  it("resyncs immediately when the reconnect snapshot is ahead (missed while offline)", () => {
    const { tracker, reasons } = setup();
    tracker.observeSnapshot(9);
    expect(reasons).toEqual(["snapshot"]);
  });

  it("does not resync for an up-to-date snapshot", () => {
    const { tracker, reasons } = setup();
    tracker.observeSnapshot(5);
    expect(reasons).toEqual([]);
  });

  it("detects a lost event through the periodic server revision", () => {
    const { tracker, reasons } = setup();
    tracker.observeServerRevision(6);
    vi.advanceTimersByTime(1001);
    expect(reasons).toEqual(["server_revision"]);
  });

  it("ignores a stale event for the same key", () => {
    const { tracker } = setup();
    expect(tracker.observeEvent(8, "block-a")).toBe(true);
    expect(tracker.observeEvent(7, "block-a")).toBe(false);
    expect(tracker.observeEvent(7, "block-b")).toBe(true);
  });

  it("applies events without revision (older server) without bookkeeping", () => {
    const { tracker, reasons } = setup();
    expect(tracker.observeEvent(undefined, "block-a")).toBe(true);
    vi.advanceTimersByTime(5000);
    expect(tracker.known()).toBe(5);
    expect(reasons).toEqual([]);
  });

  it("resyncs again when an event newer than the loaded state arrived during the resync", () => {
    const { tracker, reasons } = setup();
    tracker.observeSnapshot(8);
    expect(reasons).toEqual(["snapshot"]);
    tracker.beginResync();
    tracker.observeEvent(9, "block-a");
    tracker.markSynced(8);
    vi.advanceTimersByTime(1001);
    expect(reasons).toEqual(["snapshot", "behind_after_resync"]);
    tracker.beginResync();
    tracker.markSynced(9);
    vi.advanceTimersByTime(5000);
    expect(reasons).toEqual(["snapshot", "behind_after_resync"]);
    expect(tracker.known()).toBe(9);
  });

  it("reloads everything when the revision goes backwards", () => {
    const { tracker, reasons } = setup();
    tracker.observeSnapshot(2);
    expect(reasons).toEqual(["regression"]);
  });
});
