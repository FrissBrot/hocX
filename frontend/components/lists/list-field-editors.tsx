"use client";

// Zellen-Editoren der Feldtypen (1.17, L2) für die Listentabelle (/lists und Protokoll): Zahl nach
// Schweizer Format, Datum über DateInput, Auswahl über Select, Ja/Nein als Checkbox. Wird über
// useFieldEditors nachgeladen.
import { useEffect, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { DateInput } from "@/components/ui/date-input";
import { Select } from "@/components/ui/select";
import { compareTyped, FieldLike, formatFieldNumber, numberText, optionsOf, parseNumberInput } from "@/lib/fields/field-values";

type FieldValue = Record<string, unknown>;
type StructuredListValue = FieldValue;

export function FieldCellEditor({
  field,
  value,
  disabled,
  onSave,
}: {
  field: FieldLike & { title?: string };
  value: FieldValue;
  disabled?: boolean;
  onSave: (value: FieldValue) => void;
}) {
  const t = useTranslations("lists.table");
  if (field.value_type === "number") {
    return (
      <NumberCellInput
        field={field}
        value={value}
        label={field.title ?? ""}
        invalidLabel={t("numberInvalid")}
        disabled={disabled}
        onCommit={(text) => onSave({ number_value: text || null })}
      />
    );
  }
  if (field.value_type === "date") {
    return (
      <DateInput
        className="structured-list-date"
        aria-label={field.title}
        value={typeof value.date_value === "string" ? value.date_value : ""}
        disabled={disabled}
        onChange={(iso) => onSave({ date_value: iso || null })}
      />
    );
  }
  if (field.value_type === "choice") {
    return (
      <Select
        className="structured-list-choice"
        aria-label={field.title}
        value={typeof value.option_id === "string" ? value.option_id : ""}
        disabled={disabled}
        onChange={(event) => onSave({ option_id: event.target.value || null })}
      >
        <option value="">{t("choiceNone")}</option>
        {optionsOf(field).map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
      </Select>
    );
  }
  return (
    <input
      type="checkbox"
      className="structured-list-check"
      aria-label={field.title}
      checked={value.bool_value === true}
      disabled={disabled}
      onChange={(event) => onSave({ bool_value: event.target.checked })}
    />
  );
}

/** Zahl in einer Tabellenzelle: Eingabe nach Schweizer Format (1’234.50, Komma und Punkt), gespeichert
 * erst beim Verlassen oder mit Enter; Ungültiges markiert das Feld und bleibt ungespeichert. */
function NumberCellInput({
  field,
  value,
  label,
  invalidLabel,
  disabled,
  onCommit,
}: {
  field: FieldLike;
  value: StructuredListValue;
  label: string;
  invalidLabel: string;
  disabled?: boolean;
  onCommit: (text: string) => void;
}) {
  // Im Feld mit den Nachkommastellen der Spalte, ohne Einheit (die steht daneben)
  const stored = numberText(value);
  const committed = stored == null ? "" : formatFieldNumber(field, stored, { withUnit: false });
  const [text, setText] = useState(committed);
  const [invalid, setInvalid] = useState(false);
  const errorId = useId();
  useEffect(() => {
    setText(committed);
    setInvalid(false);
  }, [committed]);

  function commit() {
    const parsed = parseNumberInput(text);
    if (parsed === null) {
      setInvalid(true);
      return;
    }
    setInvalid(false);
    const unchanged = parsed === "" ? numberText(value) == null : compareTyped(field, { number_value: parsed }, value) === 0;
    if (unchanged) {
      setText(committed);
      return;
    }
    onCommit(parsed);
  }

  const unit = field.config?.unit;
  return (
    <span className="structured-list-number">
      <input
        className="structured-list-field num num-end"
        inputMode="decimal"
        value={text}
        aria-label={label}
        aria-invalid={invalid || undefined}
        aria-describedby={invalid ? errorId : undefined}
        title={invalid ? invalidLabel : undefined}
        disabled={disabled}
        onChange={(event) => {
          setText(event.target.value);
          if (invalid) setInvalid(parseNumberInput(event.target.value) === null);
        }}
        onBlur={commit}
        onKeyDown={(event) => {
          if (event.key === "Enter") commit();
        }}
      />
      {unit ? <span className="structured-list-unit" aria-hidden="true">{unit}</span> : null}
      {invalid ? <span id={errorId} className="visually-hidden">{invalidLabel}</span> : null}
    </span>
  );
}
