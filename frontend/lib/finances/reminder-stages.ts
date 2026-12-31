import type { BadgeVariant } from "@/components/ui/badge";

/** Bezeichnung einer Stufe wie der Server (invoice_reminder_service.stage_kind). */
export function stageKind(level: number, stageCount: number): "reminder" | "dunning_first" | "dunning_last" {
  if (level <= 1) return "reminder";
  if (stageCount === 2) return "dunning_last";
  return level === 2 ? "dunning_first" : "dunning_last";
}

/** Farbe des Stufen-Badges in Einstellungen und Reiter «Erinnerungen» (1.19 Design Nr. 111/113: blau, gelb, rot). */
export function stageBadgeVariant(kind: string | undefined): BadgeVariant {
  if (kind === "dunning_last") return "danger";
  if (kind === "dunning_first") return "warning";
  return "info";
}

/** Tage je Stufe müssen aufsteigen: Index der ersten Stufe, deren Tage nicht grösser sind als die der vorigen, sonst -1. */
export function firstNonAscendingStage(days: number[]): number {
  for (let i = 1; i < days.length; i += 1) {
    if (!(days[i] > days[i - 1])) return i;
  }
  return -1;
}

/** Tage nach Fälligkeit als ganze Zahl von 1 bis 365, sonst null. */
export function parseStageDays(text: string): number | null {
  const trimmed = text.trim();
  if (!/^\d{1,3}$/.test(trimmed)) return null;
  const value = Number(trimmed);
  return value >= 1 && value <= 365 ? value : null;
}
