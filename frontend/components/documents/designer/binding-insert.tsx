"use client";

import "@/app/styles/studio-dialogs.css";

// Trefferliste beim Einfügen eines Datenfelds per «{» im Text (Studio P3, Design 45feb388e3e2 Zustand
// 04). Der Fokus bleibt im Textfeld (aria-activedescendant); ↑↓ wählen, Enter fügt ein, Esc schliesst
// (Tasten in fields.tsx). Wird erst beim ersten «{» geladen.

import { useTranslations } from "next-intl";

import { accessHintKey, BindingOption } from "@/components/documents/designer/binding-options";

type Props = {
  id: string;
  options: BindingOption[];
  active: number;
  onPick: (option: BindingOption) => void;
  onHover: (index: number) => void;
};

export function optionId(listId: string, index: number): string {
  return `${listId}-option-${index}`;
}

export function BindingInsertList({ id, options, active, onPick, onHover }: Props) {
  const t = useTranslations("documentStudio");
  return (
    <div className="dropdown-panel studio-field-insert" role="listbox" id={id} aria-label={t("fieldInsert.label")}>
      <div className="dropdown-panel-scroll">
        {options.length === 0 ? (
          <div className="studio-field-insert-empty">{t("fieldInsert.empty")}</div>
        ) : (
          options.map((option, index) => {
            const hint = [accessHintKey(option.access) ? t(accessHintKey(option.access)!) : "", option.restricted ? t("fields.noPermission") : "", option.needsProtocol ? t("fields.needsProtocol") : ""].filter(Boolean).join(" · ");
            return (
              <button
                key={option.path}
                id={optionId(id, index)}
                type="button"
                role="option"
                tabIndex={-1}
                aria-selected={index === active}
                aria-disabled={option.restricted || undefined}
                className={index === active ? "dropdown-option studio-field-insert-option studio-field-insert-active" : "dropdown-option studio-field-insert-option"}
                // mousedown hält den Fokus im Textfeld, ausgelöst wird per click (auch per Tastatur in fields.tsx)
                onMouseDown={(event) => event.preventDefault()}
                onMouseEnter={() => onHover(index)}
                onClick={() => !option.restricted && onPick(option)}
              >
                <span className="studio-field-insert-name">
                  <span className="muted">{option.group} › </span>
                  {option.label}
                  {hint ? <small className="studio-field-insert-hint">{hint}</small> : null}
                </span>
                <span className="studio-field-insert-type">{t(`bindingType.${option.type}`)}</span>
              </button>
            );
          })
        )}
      </div>
      <p className="studio-field-insert-keys" aria-hidden="true">
        {t("fieldInsert.keys")}
      </p>
    </div>
  );
}
