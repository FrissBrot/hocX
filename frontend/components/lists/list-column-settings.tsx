"use client";

// Einstellungen einer Listenspalte (1.17, L2): Pflichtfeld, Zahl (Nachkommastellen, Einheit),
// Auswahl (Optionen anlegen, umbenennen, sortieren, entfernen). Entfernte Optionen, die noch
// gewählt sind, zeigen die Anzahl und die Wahl «Werte leeren» oder «auf andere Option umhängen»
// (Entscheid F6) – im Spalten-Dialog selbst, kein zweites Modal. Wird erst beim Öffnen des
// Dialogs nachgeladen (Budget der Listen-Seite).
import { useTranslations } from "next-intl";

import { ReorderButtons } from "@/components/ui/reorder-buttons";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { reorderKeyDown } from "@/lib/a11y/reorder";
import { canConvert } from "@/lib/fields/can-convert";
import { isRequirable, MAX_DECIMALS, MAX_OPTION_LABEL, MAX_OPTIONS, MAX_UNIT } from "@/lib/fields/field-values";
import { ColumnFormState, FormOption, newOptionKey, optionMoveOf, removedOptions, requiredOf } from "@/lib/lists/save-list";

export type ListColumnSettingsProps = {
  column: ColumnFormState;
  /** Zugänglicher Kontext, z. B. «Spalte 2» */
  index: number;
  /** Wie viele geladene Einträge eine gespeicherte Option gewählt haben */
  optionUsage: (columnId: string, optionId: string) => number;
  onChange: (patch: Partial<ColumnFormState>) => void;
};

const DECIMAL_CHOICES = Array.from({ length: MAX_DECIMALS + 1 }, (_, value) => value);

export function ListColumnSettings({ column, index, optionUsage, onChange }: ListColumnSettingsProps) {
  const t = useTranslations("lists.fieldSettings");
  const number = index + 1;
  const options = column.options ?? [];
  const labels = options.map((option) => option.label.trim().toLocaleLowerCase()).filter(Boolean);
  const duplicate = labels.find((label, position) => labels.indexOf(label) !== position);

  const setOptions = (next: FormOption[]) => onChange({ options: next });
  const moveOption = (from: number, to: number) => {
    if (to < 0 || to >= options.length || from === to) return;
    const next = [...options];
    const [moved] = next.splice(from, 1);
    next.splice(to, 0, moved);
    setOptions(next);
  };
  const removed = removedOptions(column)
    .map((option) => ({ ...option, count: column.id ? optionUsage(column.id, option.id) : 0 }))
    .filter((option) => option.count > 0);
  // Ziel: nur Optionen, die schon gespeichert sind (neue bekommen ihre ID erst beim Speichern)
  const targets = options.filter((option) => option.id && option.label.trim());
  const required = requiredOf(column);
  const atLimit = options.length >= MAX_OPTIONS;
  const removedNote = !required ? null : targets.length ? "requiredOnlyMove" : "requiredNeedsTarget";

  // Umwandlung Text -> Auswahl (1.17, L4): die Optionen bildet der Server aus den vorhandenen Werten
  const optionsFromValues = Boolean(column.id && column.savedType && column.value_type === "choice" && canConvert(column.savedType, "choice"));

  if (column.value_type === "boolean") return null;

  return (
    <div className="list-column-settings">
      {isRequirable(column.value_type) ? (
        <Switch
          checked={Boolean(column.is_required)}
          onChange={(checked) => onChange({ is_required: checked })}
          label={t("required")}
          ariaLabel={t("requiredFor", { number })}
          help={column.is_required && !column.savedRequired ? t("requiredHelp") : undefined}
        />
      ) : null}

      {column.value_type === "number" ? (
        <div className="two-col">
          <label className="field-stack">
            <span className="field-label">{t("decimals")}</span>
            <Select
              aria-label={t("decimalsFor", { number })}
              value={column.decimals == null ? "" : String(column.decimals)}
              onChange={(event) => onChange({ decimals: event.target.value === "" ? null : Number(event.target.value) })}
            >
              <option value="">{t("decimalsAuto")}</option>
              {DECIMAL_CHOICES.map((value) => <option key={value} value={value}>{value}</option>)}
            </Select>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("unit")}</span>
            <input
              aria-label={t("unitFor", { number })}
              value={column.unit ?? ""}
              maxLength={MAX_UNIT}
              placeholder={t("unitPlaceholder")}
              onChange={(event) => onChange({ unit: event.target.value })}
            />
          </label>
        </div>
      ) : null}

      {optionsFromValues ? <span className="field-help">{t("optionsFromValues")}</span> : null}

      {column.value_type === "choice" && !optionsFromValues ? (
        <div className="field-stack">
          <span className="field-label">{t("options")}</span>
          {options.length ? (
            <ol className="list-option-rows">
              {options.map((option, position) => (
                <li key={option.key} className="list-option-row">
                  <input
                    aria-label={t("optionLabel", { number: position + 1, column: number })}
                    aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
                    aria-invalid={duplicate && option.label.trim().toLocaleLowerCase() === duplicate ? true : undefined}
                    data-reorder-key={`list-option-${option.key}`}
                    value={option.label}
                    maxLength={MAX_OPTION_LABEL}
                    placeholder={t("optionPlaceholder")}
                    onChange={(event) => setOptions(options.map((entry) => (entry.key === option.key ? { ...entry, label: event.target.value } : entry)))}
                    onKeyDown={(event) => reorderKeyDown(event, { index: position, count: options.length, move: moveOption, focusKey: `list-option-${option.key}` })}
                  />
                  <ReorderButtons itemKey={`list-option-move-${option.key}`} name={option.label || t("optionPlaceholder")} index={position} count={options.length} onMove={moveOption} />
                  <button
                    type="button"
                    className="button-icon-soft button-icon-soft-danger"
                    aria-label={t("removeOption", { label: option.label || t("optionPlaceholder") })}
                    onClick={() => setOptions(options.filter((entry) => entry.key !== option.key))}
                  >
                    ×
                  </button>
                </li>
              ))}
            </ol>
          ) : (
            <span className="field-help">{t("optionsEmpty")}</span>
          )}
          {duplicate ? <span className="field-error" role="alert">{t("optionDuplicate")}</span> : null}
          <div className="u-flex u-wrap u-gap-2">
            <button
              type="button"
              className="button-secondary"
              disabled={atLimit}
              onClick={() => setOptions([...options, { key: newOptionKey(), label: "" }])}
            >
              {t("addOption")}
            </button>
            {atLimit ? <span className="field-help">{t("optionsLimit", { max: MAX_OPTIONS })}</span> : null}
          </div>
        </div>
      ) : null}

      {removed.length ? (
        <div className="list-option-removed" role="group" aria-label={t("removedTitle")}>
          <strong>{t("removedTitle")}</strong>
          {removed.map((option) => {
            const move = optionMoveOf(column, option.id);
            return (
              <div key={option.id} className="list-option-removed-row">
                <span>{t("removedUsed", { label: option.label, count: option.count })}</span>
                <Select
                  aria-label={t("removedAction", { label: option.label })}
                  value={move ?? ""}
                  onChange={(event) => onChange({ optionMoves: { ...(column.optionMoves ?? {}), [option.id]: event.target.value || null } })}
                >
                  {required ? null : <option value="">{t("clearValues")}</option>}
                  {targets.map((target) => <option key={target.id} value={target.id}>{t("moveTo", { label: target.label.trim() })}</option>)}
                </Select>
                <button
                  type="button"
                  className="button-ghost"
                  onClick={() => setOptions([...options, { key: option.id, id: option.id, label: option.label }])}
                >
                  {t("restore")}
                </button>
              </div>
            );
          })}
          {removedNote ? <span className={removedNote === "requiredNeedsTarget" ? "field-error" : "field-help"}>{t(removedNote)}</span> : null}
        </div>
      ) : null}
    </div>
  );
}
