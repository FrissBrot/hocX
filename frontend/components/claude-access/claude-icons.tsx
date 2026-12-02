import type { ClaudeArea } from "@/lib/claude-access/types";
import type { ClaudePresetId } from "@/lib/claude-access/presets";

// Strich-Icons des Ablaufs «Claude verbinden» (Design 2026-12-02): Bereiche, Zweck-Vorlagen und
// Hinweise. Rein dekorativ (aria-hidden), Farbe über currentColor.

type IconName = ClaudeArea | ClaudePresetId | "link" | "shield" | "lock" | "warning" | "never" | "check" | "copy" | "success" | "key"
  | "eye" | "cash" | "undo" | "spark" | "minus" | "close" | "clock" | "info" | "alert" | "chevron" | "dot";

const PATHS: Record<IconName, string[]> = {
  protocols: ["M7 3.5h7l4 4v13H7zM14 3.5v4h4M10 12h5M10 16h5"],
  photos: ["M3 20l7-14 4 8 2-3 5 9z"],
  files: ["M3.5 7h7l2 2h8v10h-17z"],
  submissions: ["M12 15V4m0 0L8 8m4-4 4 4M5 20h14"],
  todos: ["M5 12.5l4 4L19 7"],
  events: ["M4 6h16v14H4zM4 10h16M8 3v4M16 3v4"],
  summary: ["M4 6h16M4 12h10M4 18h13"],
  camp: ["M3 20 12 4l9 16zM9 20l3-6 3 6"],
  report: ["M4 20V10M10 20V4M16 20v-7M22 20H2"],
  custom: ["M4 6h11M4 12h7M4 18h9M18 9v6M15 12h6"],
  link: ["M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1"],
  shield: ["M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z"],
  lock: ["M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 017 0v3"],
  warning: ["M12 3 2 20h20L12 3z", "M12 10v4M12 17h.01"],
  never: ["M6 18L18 6"],
  check: ["M5 12.5l4.5 4.5L19 7.5"],
  copy: ["M9 9h11v11H9zM5 15H4V4h11v1"],
  success: ["m8 12 3 3 5-6"],
  key: ["M8 12a4 4 0 118 0 4 4 0 01-8 0zM14.8 14.8L20 20M17 17l2-2"],
  eye: ["M2.5 12s3.5-6.5 9.5-6.5S21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 15a3 3 0 100-6 3 3 0 000 6z"],
  cash: ["M4 6h16v12H4zM4 10h16M8 15h3"],
  undo: ["M4 12a8 8 0 108-8H8M4 4v4h4"],
  spark: ["M12 2l2.2 7.1L21 12l-6.8 2.9L12 22l-2.2-7.1L3 12l6.8-2.9z"],
  minus: ["M8 12h8"],
  close: ["M6 6l12 12M18 6L6 18"],
  clock: ["M12 7v5l3 2M21 12a9 9 0 11-18 0 9 9 0 0118 0z"],
  info: ["M12 11v5M12 8h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"],
  alert: ["M12 8v5M12 16.5h.01M10.3 3.9L2.6 17.5A2 2 0 004.3 20.5h15.4a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z"],
  chevron: ["M6 9l6 6 6-6"],
  dot: ["M12 12h.01"],
};

const FILLED: Partial<Record<IconName, true>> = { spark: true };

const CIRCLE: Partial<Record<IconName, true>> = { never: true, success: true };

export function ClaudeIcon({ name, size = 18, strokeWidth = 1.75 }: { name: IconName; size?: number; strokeWidth?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill={FILLED[name] ? "currentColor" : "none"} stroke={FILLED[name] ? "none" : "currentColor"} strokeWidth={strokeWidth}
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      {CIRCLE[name] ? <circle cx="12" cy="12" r="9" /> : null}
      {PATHS[name].map((d) => <path key={d} d={d} />)}
    </svg>
  );
}
