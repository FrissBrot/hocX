"use client";

import { useId } from "react";
import { useTranslations } from "next-intl";

import { CYCLE_PRESETS, type CyclePresetId, formatCycleName } from "@/lib/cycles/cycle-presets";

/**
 * Auswahl einer Jahreszyklus-Vorlage (Kalenderjahr, Scharjahr, Saison, GV-Jahr) samt Stichtag und
 * Namensmuster. Vertrag (gemeinsam für Einrichtungs-Assistent und Zyklen-Seite):
 * `CyclePresetPicker({ value, onChange })`. Stichtag frei nur beim GV-Jahr und bei «custom».
 */
export type CyclePresetValue = {
  presetId: CyclePresetId | "custom";
  resetMonth: number;
  resetDay: number;
  name: string;
  namePattern: string;
};

type TFunc = (key: string, values?: Record<string, string | number>) => string;

export function cyclePresetValue(presetId: CyclePresetId, t: TFunc): CyclePresetValue {
  const preset = CYCLE_PRESETS.find((entry) => entry.id === presetId) ?? CYCLE_PRESETS[0];
  return {
    presetId: preset.id,
    resetMonth: preset.resetMonth,
    resetDay: preset.resetDay,
    name: t(`presets.${preset.id}.name`),
    namePattern: t(`presets.${preset.id}.pattern`),
  };
}

function currentCycleYear(resetMonth: number, resetDay: number): number {
  const today = new Date();
  const month = today.getMonth() + 1;
  const afterReset = month > resetMonth || (month === resetMonth && today.getDate() > resetDay);
  return afterReset ? today.getFullYear() : today.getFullYear() - 1;
}

export function CyclePresetPicker({ value, onChange }: { value: CyclePresetValue; onChange: (value: CyclePresetValue) => void }) {
  const t = useTranslations("cycles");
  const name = useId();
  const preset = CYCLE_PRESETS.find((entry) => entry.id === value.presetId);
  const freeReset = value.presetId === "custom" || Boolean(preset?.customReset);
  const startYear = currentCycleYear(value.resetMonth, value.resetDay);
  // Kalenderjahr: cycle_year ist das Startjahr; bei 31.12. beginnt der Zyklus am 1.1. desselben Jahres
  const previewYear = value.resetMonth === 12 && value.resetDay === 31 ? startYear + 1 : startYear;

  return (
    <div className="cycle-preset-picker">
      <fieldset className="setup-choice-list">
        <legend className="field-label">{t("presetsLegend")}</legend>
        {CYCLE_PRESETS.map((entry) => (
          <label key={entry.id} className={`setup-choice${value.presetId === entry.id ? " setup-choice-active" : ""}`}>
            <input type="radio" name={name} checked={value.presetId === entry.id} onChange={() => onChange(cyclePresetValue(entry.id, t))} />
            <span className="setup-choice-text">
              <strong>{t(`presets.${entry.id}.name`)}</strong>
              <span className="muted">{t(`presets.${entry.id}.description`)}</span>
            </span>
          </label>
        ))}
      </fieldset>
      {freeReset ? (
        <div className="two-col">
          <label className="field-stack">
            <span className="field-label">{t("resetDayLabel")}</span>
            <input type="number" min={1} max={31} value={value.resetDay} onChange={(event) => onChange({ ...value, resetDay: Number(event.target.value) || 1 })} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("resetMonthLabel")}</span>
            <input type="number" min={1} max={12} value={value.resetMonth} onChange={(event) => onChange({ ...value, resetMonth: Math.min(12, Math.max(1, Number(event.target.value) || 1)) })} />
          </label>
        </div>
      ) : null}
      <div className="two-col">
        <label className="field-stack">
          <span className="field-label">{t("nameLabel")}</span>
          <input value={value.name} onChange={(event) => onChange({ ...value, name: event.target.value })} required />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("patternLabel")}</span>
          <input value={value.namePattern} onChange={(event) => onChange({ ...value, namePattern: event.target.value })} />
          <span className="field-help">
            {t("patternHelpPreviewLabel")} {formatCycleName(value.namePattern, previewYear)}
          </span>
        </label>
      </div>
    </div>
  );
}
