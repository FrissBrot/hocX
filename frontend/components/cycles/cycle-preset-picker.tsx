"use client";

import { useId } from "react";
import { useTranslations } from "next-intl";

import { CYCLE_PRESETS, type CyclePresetId } from "@/lib/cycles/cycle-presets";

/**
 * Vorlagen für einen neuen Jahreszyklus (1.11): Kalenderjahr, Scharjahr, Saison, GV-Jahr oder
 * «Eigener». Gemeinsam für die Seite «Jahreszyklus» und den Einrichtungs-Assistenten (Schritt
 * «cycle»). Native Radio-Gruppe: Tab springt in die Gruppe, Pfeiltasten wechseln die Vorlage.
 * Beim GV-Jahr und «Eigener» erscheinen die Felder für den Stichtag; Name und Namensmuster füllt
 * die Vorlage vor (die Seite zeigt sie zum Anpassen, der Assistent übernimmt sie).
 */
export type CyclePresetValue = {
  presetId: CyclePresetId | "custom";
  resetMonth: number;
  resetDay: number;
  name: string;
  namePattern: string;
};

type TFunc = (key: string, values?: Record<string, string | number>) => string;

/** Vorgabewert einer Vorlage (Texte in der UI-Sprache, `t` aus dem Namespace «cycles»). */
export function cyclePresetValue(presetId: CyclePresetId | "custom", t: TFunc, previous?: CyclePresetValue): CyclePresetValue {
  if (presetId === "custom") {
    return { presetId, resetMonth: previous?.resetMonth ?? 12, resetDay: previous?.resetDay ?? 31, name: "", namePattern: "" };
  }
  const preset = CYCLE_PRESETS.find((entry) => entry.id === presetId)!;
  return {
    presetId,
    resetMonth: preset.resetMonth,
    resetDay: preset.resetDay,
    name: t(`presets.${preset.id}.name`),
    namePattern: t(`presets.${preset.id}.pattern`),
  };
}

/** Body für POST /api/cycle-configs. */
export function cyclePresetBody(value: CyclePresetValue, options: { isPrimary?: boolean } = {}) {
  return {
    name: value.name.trim(),
    name_pattern: value.namePattern.trim() || null,
    reset_month: value.resetMonth,
    reset_day: value.resetDay,
    ...(options.isPrimary ? { is_primary: true } : {}),
  };
}

function inRange(value: number, min: number, max: number): boolean {
  return Number.isInteger(value) && min <= value && value <= max;
}

export function cyclePresetValid(value: CyclePresetValue): boolean {
  return value.name.trim().length > 0 && inRange(value.resetMonth, 1, 12) && inRange(value.resetDay, 1, 31);
}

export function CyclePresetPicker({
  value,
  onChange,
  legend,
  showResetFields = true,
}: {
  value: CyclePresetValue;
  onChange: (value: CyclePresetValue) => void;
  legend?: string;
  /** false: der Aufrufer zeigt die Stichtag-Felder selbst (Mobil) */
  showResetFields?: boolean;
}) {
  const t = useTranslations("cycles");
  const name = useId();
  const customReset = value.presetId === "custom" || CYCLE_PRESETS.find((preset) => preset.id === value.presetId)?.customReset;
  const options: { id: CyclePresetId | "custom"; title: string; description: string }[] = [
    ...CYCLE_PRESETS.map((preset) => ({
      id: preset.id,
      title: t(`presets.${preset.id}.name`),
      description: t(`presets.${preset.id}.description`),
    })),
    { id: "custom", title: t("presets.custom.name"), description: t("presets.custom.description") },
  ];

  return (
    <div className="cycle-preset-picker">
      <fieldset className="cycle-preset-options">
        <legend className="field-label">{legend ?? t("presets.legend")}</legend>
        {options.map((option) => (
          <label
            key={option.id}
            className={value.presetId === option.id ? "cycle-preset-tile cycle-preset-tile-active" : "cycle-preset-tile"}
          >
            <input
              type="radio"
              name={name}
              value={option.id}
              checked={value.presetId === option.id}
              onChange={() => onChange(cyclePresetValue(option.id, t, value))}
            />
            <span className="cycle-preset-tile-text">
              <strong>{option.title}</strong>
              <span className="muted">{option.description}</span>
            </span>
          </label>
        ))}
      </fieldset>
      {!showResetFields ? null : customReset ? (
        <div className="two-col">
          <label className="field-stack">
            <span className="field-label">{t("resetMonthLabel")}</span>
            <input
              type="number"
              min={1}
              max={12}
              required
              value={value.resetMonth}
              onChange={(event) => onChange({ ...value, resetMonth: Number(event.target.value) })}
            />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("resetDayLabel")}</span>
            <input
              type="number"
              min={1}
              max={31}
              required
              value={value.resetDay}
              onChange={(event) => onChange({ ...value, resetDay: Number(event.target.value) })}
            />
          </label>
        </div>
      ) : (
        <p className="field-help">{t("presets.resetFixed", { day: value.resetDay, month: value.resetMonth })}</p>
      )}
    </div>
  );
}
