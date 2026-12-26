import { describe, expect, it } from "vitest";

import { groupPendingNotices } from "@/components/submission-assignments/submission-display-date-notices";
import type { SubmissionDisplayDateNotice } from "@/types/api";

function notice(id: string, overrides: Partial<SubmissionDisplayDateNotice> = {}): SubmissionDisplayDateNotice {
  return {
    id, element_ref: "event-a", target_date: "2026-06-14", file_count: 3, status: "pending", failed_count: 0,
    created_at: "2026-06-20T10:00:00Z", submitted_at: null, decided_at: null, decided_by_name: null, ...overrides,
  };
}

describe("groupPendingNotices", () => {
  it("fasst offene Uploads desselben Termins zusammen und lässt erledigte weg", () => {
    const groups = groupPendingNotices([
      notice("1"), notice("2"), notice("3", { element_ref: "event-b" }), notice("4", { status: "confirmed" }),
    ]);
    expect(groups.map((group) => [group.elementRef, group.notices.map((n) => n.id)])).toEqual([
      ["event-a", ["1", "2"]],
      ["event-b", ["3"]],
    ]);
  });
});
