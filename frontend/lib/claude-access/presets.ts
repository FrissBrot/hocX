// Zweck-Vorlagen des Assistenten «Claude verbinden» (Design 2026-12-02, Schritt 1): eine Vorlage
// wählt passende Bereiche vor; alles ist danach änderbar. Reine Hilfsfunktionen ohne React.

import { toggleArea } from "@/lib/claude-access/config";
import { CLAUDE_AREAS, type ClaudeArea, type ClaudeConnectionConfig } from "@/lib/claude-access/types";

export type ClaudePresetId = "summary" | "camp" | "report" | "custom";

export const CLAUDE_PRESETS: ReadonlyArray<{ id: ClaudePresetId; areas: readonly ClaudeArea[] }> = [
  { id: "summary", areas: ["protocols", "todos"] },
  { id: "camp", areas: ["events", "todos", "files"] },
  { id: "report", areas: ["protocols", "events", "photos"] },
  { id: "custom", areas: [] },
];

/** Vorlagen, die für die Person Sinn ergeben: mindestens ein Bereich erlaubt («Eigene Auswahl» immer). */
export function availablePresets(allowed: readonly ClaudeArea[]) {
  return CLAUDE_PRESETS.filter((preset) => preset.id === "custom" || preset.areas.some((area) => allowed.includes(area)));
}

/** Startvorlage beim Anlegen: «Protokolle zusammenfassen», sonst die erste passende. */
export function initialPreset(allowed: readonly ClaudeArea[]): ClaudePresetId {
  const presets = availablePresets(allowed);
  return presets.find((preset) => preset.id !== "custom")?.id ?? "custom";
}

/**
 * Bereiche der Vorlage setzen (nur erlaubte). Bereiche, die bleiben, behalten ihre Filter; neue
 * bekommen die Standardfilter (Namen ausgeblendet usw.). «Eigene Auswahl» leert die Auswahl.
 */
export function applyPreset(config: ClaudeConnectionConfig, id: ClaudePresetId, allowed: readonly ClaudeArea[]): ClaudeConnectionConfig {
  const wanted = new Set(CLAUDE_PRESETS.find((preset) => preset.id === id)?.areas ?? []);
  let next: ClaudeConnectionConfig = { ...config };
  for (const area of CLAUDE_AREAS) {
    next = toggleArea(next, area, wanted.has(area) && allowed.includes(area));
  }
  return next;
}
