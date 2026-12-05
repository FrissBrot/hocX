"use client";

// Rolle einer Listenspalte («Bezeichnung», «Verantwortliche») im Bereich «Erweitert» des
// Listen-Dialogs (1.13): Chips als Radio-Gruppe, zuerst «Automatisch · <Spalte>» (leerer Wert =
// erste passende Spalte, wie list_columns.label_column/responsible_column im Backend).
import { useTranslations } from "next-intl";

import { useRadioGroupKeys } from "@/components/ui/segmented-control";

export type RoleOption = { localId: string; title: string };

export function ListRoleChips({
  label,
  options,
  value,
  autoTitle,
  emptyMessage,
  onChange,
}: {
  label: string;
  options: RoleOption[];
  /** localId der gewählten Spalte, "" = automatisch */
  value: string;
  /** Spalte, die «Automatisch» heute nimmt */
  autoTitle: string | null;
  emptyMessage: string;
  onChange: (localId: string) => void;
}) {
  const t = useTranslations("lists");
  const choices = [{ localId: "", title: t("columns.roleAuto") }, ...options];
  const selected = Math.max(0, choices.findIndex((choice) => choice.localId === value));
  const itemProps = useRadioGroupKeys(choices.length, selected, (index) => onChange(choices[index].localId));
  if (!options.length) return <span className="list-role-empty">{emptyMessage}</span>;
  return (
    <div className="list-role-chips" role="radiogroup" aria-label={label}>
      {choices.map((choice, index) => {
        const { ref, ...keys } = itemProps(index);
        return (
          <button
            key={choice.localId || "auto"}
            ref={ref}
            type="button"
            role="radio"
            aria-checked={index === selected}
            className="list-role-chip"
            onClick={() => onChange(choice.localId)}
            {...keys}
          >
            {choice.title || t("columns.untitled")}
            {!choice.localId && autoTitle ? <small> · {autoTitle}</small> : null}
          </button>
        );
      })}
    </div>
  );
}
