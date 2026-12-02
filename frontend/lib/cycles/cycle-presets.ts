/**
 * Vorlagen für neue Jahreszyklen (1.11, Einrichtungs-Assistent Schritt «cycle» und Zyklen-Seite).
 * Stichtag = letzter Tag des Zyklus; der neue Zyklus beginnt am Tag danach.
 *
 * - Kalenderjahr: 31.12. (1.1.–31.12.), Name «2027».
 * - Scharjahr: 31.7. (1.8.–31.7.), Name «Scharjahr 2026/2027» - Pfadi/Jubla/Cevi beginnen nach dem
 *   Sommerlager.
 * - Saison: 30.6. (1.7.–30.6.). Die Saison läuft August bis Juni; der Sommer (Juli) gehört als Pause
 *   zur neuen Saison, damit Vorbereitungen im Juli schon im neuen Zyklus liegen. 30.6. ist auch der
 *   übliche Saisonwechsel von Sportverbänden.
 * - GV-Jahr: Stichtag frei (Vorgabe 31.3., viele Vereine halten die GV im Frühling), Name
 *   «Vereinsjahr 2026/2027».
 * Die Namensmuster sind übersetzt (cycles.presets.<id>.pattern); [cy] = Startjahr, [cy_end] = Endjahr.
 */
export type CyclePresetId = "calendar" | "scoutYear" | "season" | "agmYear";

export type CyclePreset = {
  id: CyclePresetId;
  resetMonth: number;
  resetDay: number;
  /** Stichtag frei wählbar (GV-Jahr) */
  customReset: boolean;
};

export const CYCLE_PRESETS: readonly CyclePreset[] = [
  { id: "calendar", resetMonth: 12, resetDay: 31, customReset: false },
  { id: "scoutYear", resetMonth: 7, resetDay: 31, customReset: false },
  { id: "season", resetMonth: 6, resetDay: 30, customReset: false },
  { id: "agmYear", resetMonth: 3, resetDay: 31, customReset: true },
];

type TFunc = (key: string, values?: Record<string, string | number>) => string;

/** Name und Namensmuster einer Vorlage in der UI-Sprache (`t` aus dem Namespace «cycles»). */
export function cyclePresetPayload(preset: CyclePreset, t: TFunc, reset?: { month: number; day: number }) {
  return {
    name: t(`presets.${preset.id}.name`),
    name_pattern: t(`presets.${preset.id}.pattern`),
    reset_month: reset?.month ?? preset.resetMonth,
    reset_day: reset?.day ?? preset.resetDay,
  };
}

/** Vorschau eines Namensmusters (wie backend/app/core/cycle_utils.format_cycle_name). */
export function formatCycleName(pattern: string | null | undefined, cycleYear: number): string {
  if (!pattern) return `${cycleYear}/${cycleYear + 1}`;
  return pattern
    .replaceAll("[cy_end]", String(cycleYear + 1))
    .replaceAll("{cy_end}", String(cycleYear + 1))
    .replaceAll("[cy]", String(cycleYear))
    .replaceAll("{cy}", String(cycleYear));
}
