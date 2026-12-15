import { describe, expect, it } from "vitest";

import type { InboxItem } from "@/types/api";

import { IntlMessageFormat } from "intl-messageformat";

import de from "@/messages/de/inbox.json";

import { dayBucket, groupOfCategory, inboxBadge, inboxHref, inboxSubtitle, inboxTitle, kindKey } from "./inbox-model";
import { nextDelay, POLL_BASE_MS, POLL_ERROR_MAX_MS, POLL_MAX_MS } from "./inbox-store";

function item(overrides: Partial<InboxItem>): InboxItem {
  return {
    id: "i", category: "todo_new", kind: "todo.assigned", subject_type: "todo", subject_ref: "abc", title: "", params: {}, count: 1,
    created_at: "2026-12-01T08:00:00Z", updated_at: "2026-12-01T08:00:00Z", read: false, resolved: false, ...overrides,
  };
}

describe("inbox-model", () => {
  it("führt auf das Subjekt", () => {
    expect(inboxHref(item({}))).toBe("/todos?todo=abc");
    expect(inboxHref(item({ subject_type: "fine" }))).toBe("/fines?fine=abc");
    expect(inboxHref(item({ subject_type: "import_job" }))).toBe("/files/import?job=abc");
    expect(inboxHref(item({ subject_type: "claude_connection", kind: "claude.daily_limit" }))).toBe("/tenant-settings/claude");
    expect(inboxHref(item({ subject_type: "notice" }))).toBeNull();
    expect(inboxHref(item({ subject_type: "nonprofit", kind: "platform.nonprofit_expiring" }))).toBe("/tenant-settings/abo?tab=nonprofit");
    expect(inboxHref(item({ subject_type: "package_request", subject_ref: "assistant", kind: "platform.package_booked" }))).toBe("/tenant-settings/abo?tab=assistant");
    expect(inboxHref(item({ subject_type: "package_request", subject_ref: "storage", kind: "platform.package_rejected" }))).toBe("/tenant-settings/abo?tab=storage");
  });

  it("ordnet Kategorien Bereichen zu, unbekannte nur unter «Alle»", () => {
    expect(groupOfCategory("todo_reminders")).toBe("todos");
    expect(groupOfCategory("account")).toBe("security");
    expect(groupOfCategory("platform_notices")).toBe("org");
    expect(groupOfCategory("neu_von_anderem_paket")).toBeNull();
    expect(kindKey("cloud_import.needs_reauth")).toBe("cloud_import_needs_reauth");
  });

  it("kennzeichnet ohne Warnfarbe bei Sicherheitshinweisen", () => {
    expect(inboxBadge(item({ kind: "todo.overdue" }))?.tone).toBe("danger");
    expect(inboxBadge(item({ kind: "security.login_new_device", subject_type: "account" }))).toBeNull();
    expect(inboxBadge(item({ resolved: true }))?.key).toBe("badge.resolved");
  });

  it("nennt vertrauliche Termine ohne Titel (K6), ältere Einträge mit Titel", () => {
    const messages = de.kinds as Record<string, Record<string, string>>;
    const t = Object.assign(
      (key: string, values?: Record<string, string | number>) => {
        const [, kind, field] = key.split(".");
        return String(new IntlMessageFormat(messages[kind][field], "de").format(values));
      },
      { has: (key: string) => Boolean(messages[key.split(".")[1]]?.[key.split(".")[2]]) },
    );
    const moved = item({ kind: "event.rescheduled", subject_type: "event", title: "", params: { confidential: "yes" } });
    expect(inboxTitle(moved, t)).toBe("Termin verschoben: vertraulicher Termin");
    expect(inboxTitle(item({ kind: "event.rescheduled", subject_type: "event", title: "Sommerlager", params: {} }), t)).toBe("Termin verschoben: Sommerlager");
  });

  it("zeigt Einträge zu vertraulichen Objekten neutral (K7)", () => {
    const messages = de.kinds as Record<string, Record<string, string>>;
    const t = Object.assign(
      (key: string, values?: Record<string, string | number>) => {
        const [, kind, field] = key.split(".");
        return String(new IntlMessageFormat(messages[kind][field], "de").format(values));
      },
      { has: (key: string) => Boolean(messages[key.split(".")[1]]?.[key.split(".")[2]]) },
    );
    const neutral = { title: "", params: { confidential: "yes" } };
    expect(inboxTitle(item({ kind: "todo.due_soon", ...neutral }), t)).toBe(messages.todo_due_soon.confidential);
    expect(inboxTitle(item({ kind: "fine.issued", subject_type: "fine", ...neutral }), t)).toBe(messages.fine_issued.confidential);
    expect(inboxTitle(item({ kind: "neu.art", ...neutral }), t)).toBe(messages.confidential.title);
    expect(inboxSubtitle(item({ kind: "todo.due_soon", ...neutral }), t, (iso) => iso)).toBe(messages.confidential.sub);
  });

  it("gruppiert nach Tag", () => {
    const now = new Date(2026, 11, 3, 12, 0);
    expect(dayBucket(new Date(2026, 11, 3, 8).toISOString(), now)).toBe("today");
    expect(dayBucket(new Date(2026, 11, 2, 8).toISOString(), now)).toBe("yesterday");
    expect(dayBucket(new Date(2026, 10, 29, 8).toISOString(), now)).toBe("week");
    expect(dayBucket(new Date(2026, 10, 1, 8).toISOString(), now)).toBe("older");
  });
});

describe("Abfrage des Zählers mit Backoff", () => {
  it("wartet länger, solange sich nichts ändert, und nach Fehlern", () => {
    expect(nextDelay(POLL_BASE_MS, false, false)).toBe(POLL_BASE_MS * 1.5);
    expect(nextDelay(POLL_MAX_MS, false, false)).toBe(POLL_MAX_MS);
    expect(nextDelay(POLL_MAX_MS, true, false)).toBe(POLL_BASE_MS);
    expect(nextDelay(POLL_BASE_MS, false, true)).toBe(POLL_BASE_MS * 2);
    expect(nextDelay(POLL_ERROR_MAX_MS, false, true)).toBe(POLL_ERROR_MAX_MS);
  });
});
