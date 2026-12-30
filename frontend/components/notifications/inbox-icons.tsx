// Symbole der Benachrichtigungen (Strichzeichnung wie die Navigation, Farbe aus currentColor).

import type { InboxGroup } from "@/lib/inbox/inbox-model";

const PATHS = {
  bell: "M6 16v-5a6 6 0 1112 0v5l1.5 2h-15zM10 20.5a2 2 0 004 0",
  task: "M5 12.5l4 4L19 7",
  clock: "M12 7v5l3 2M21 12a9 9 0 11-18 0 9 9 0 0118 0z",
  fine: "M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6",
  upload: "M12 15V4m0 0L8 8m4-4 4 4M5 20h14",
  done: "M12 4v11m0 0l-4-4m4 4l4-4M5 20h14",
  shield: "M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z",
  link: "M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1",
  storage: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3v12c0 1.7-3.6 3-8 3s-8-1.3-8-3zM4 6c0 1.7 3.6 3 8 3s8-1.3 8-3M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
  doc: "M7 3.5h7l4 4v13H7zM14 3.5v4h4M10 12h5M10 16h5",
  bill: "M4 6h16v12H4zM4 10h16M8 15h3",
  megaphone: "M3 11v2a1 1 0 001 1h2l5 4V6l-5 4H4a1 1 0 00-1 1zM15 9a3 3 0 010 6M18 6a7 7 0 010 12",
  check: "M5 12.5l4 4L19 7",
  dot: "M12 12m-4 0a4 4 0 108 0 4 4 0 10-8 0",
  gear: "M12 15a3 3 0 100-6 3 3 0 000 6zM4 12h2M18 12h2M12 4v2M12 18v2M6.3 6.3l1.4 1.4M16.3 16.3l1.4 1.4M6.3 17.7l1.4-1.4M16.3 7.7l1.4-1.4",
} as const;

export type InboxIconName = keyof typeof PATHS;

const GROUP_ICON: Record<InboxGroup, InboxIconName> = {
  todos: "task",
  approvals: "check",
  fines: "fine",
  submissions: "upload",
  background: "done",
  connections: "link",
  security: "shield",
  org: "megaphone",
};

function iconFor(group: InboxGroup | null | undefined, kind: string | undefined): InboxIconName {
  if (kind === "todo.due_soon" || kind === "todo.overdue") return "clock";
  if (kind === "todo.submission_done") return "upload";
  if (kind === "storage.threshold") return "storage";
  if (kind === "platform.dpa_published" || kind === "platform.subprocessors_changed") return "doc";
  if (kind === "platform.charge_reminder") return "bill";
  if (kind === "platform.package_booked" || kind === "platform.package_rejected") return "bill";
  if (kind?.startsWith("claude.")) return "link";
  return group ? GROUP_ICON[group] : "bell";
}

export function InboxIcon({ name, group, kind, size = 18 }: { name?: InboxIconName; group?: InboxGroup | null; kind?: string; size?: number }) {
  const path = PATHS[name ?? iconFor(group, kind)];
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d={path} stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
