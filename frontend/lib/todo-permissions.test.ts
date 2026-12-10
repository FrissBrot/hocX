import { describe, expect, it } from "vitest";

import { canEditOwnNotes, isSharedTodo } from "./todo-permissions";

const session = (permissions: string[]) => ({ permissions, user: { id: "me" }, current_tenant: null }) as never;

describe("eigene Notizen (Nutzerentscheide 9./10.12.2026)", () => {
  it("allows own notes on a single or child todo with todos.complete_own", () => {
    expect(canEditOwnNotes(session(["todos.complete_own"]), { assigned_user_id: null, assigned_participant_id: "me" })).toBe(true);
    expect(canEditOwnNotes(session(["todos.complete_own"]), { assigned_user_id: null, assigned_participant_id: "me", parent_id: "p" })).toBe(true);
  });
  it("keeps notes of a shared todo for those who may edit", () => {
    const shared = { assigned_user_id: null, assigned_participant_id: "me", assigned_participant_ids: ["me", "other"] };
    expect(isSharedTodo(shared)).toBe(true);
    expect(canEditOwnNotes(session(["todos.complete_own"]), shared)).toBe(false);
    expect(canEditOwnNotes(session(["meetings.edit"]), shared)).toBe(true);
  });
  it("needs the own todo", () => {
    expect(canEditOwnNotes(session(["todos.complete_own"]), { assigned_user_id: null, assigned_participant_id: "other" })).toBe(false);
  });
});
