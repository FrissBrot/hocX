import type { CycleConfigSummary } from "@/types/api";

/**
 * Hauptzyklus (1.11, Migration 0511): genau ein Jahreszyklus je Mandant ist markiert. Überall, wo
 * ein Zyklus gewählt wird, ist er vorausgewählt; die Auswahl erscheint nur bei mehr als einem.
 * Die API liefert den Hauptzyklus zuerst; ältere Antworten ohne `is_primary` fallen auf den
 * ersten Eintrag zurück.
 */
export function primaryCycle<T extends Pick<CycleConfigSummary, "id" | "is_primary">>(configs: readonly T[]): T | null {
  return configs.find((config) => config.is_primary) ?? configs[0] ?? null;
}

export function primaryCycleId(configs: readonly Pick<CycleConfigSummary, "id" | "is_primary">[]): string | null {
  return primaryCycle(configs)?.id ?? null;
}

/** Zyklus-Auswahl nur zeigen, wenn es mehr als einen Jahreszyklus gibt. */
export function showsCycleChoice(configs: readonly unknown[]): boolean {
  return configs.length > 1;
}
