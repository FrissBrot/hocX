"use client";

import { ReactNode, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";

/**
 * Neue Pendenz im Pendenzen-Block (Design «Pendenzen im Protokoll»): ruhiger Knopf «Pendenz hinzufügen»,
 * der sich zur Eingabezeile öffnet. Ohne Pendenzen im Block (oder mit angefangenem Text) ist die Zeile
 * gleich offen. Enter oder «Hinzufügen» legt an, die Zeile bleibt für die nächste Pendenz offen.
 */
export function TodoAddRow({
  value,
  onChange,
  onAdd,
  startOpen,
  children,
}: {
  value: string;
  onChange: (value: string) => void;
  onAdd: () => void;
  /** Gleich als Eingabezeile zeigen (leerer Block) */
  startOpen: boolean;
  /** Zusatzfelder zwischen Text und «Hinzufügen», z. B. Tags */
  children?: ReactNode;
}) {
  const t = useTranslations("protocols.tables");
  const [opened, setOpened] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const focusOnOpen = useRef(false);

  useEffect(() => {
    if (opened && focusOnOpen.current) {
      focusOnOpen.current = false;
      inputRef.current?.focus({ preventScroll: true });
    }
  }, [opened]);

  if (!opened && !startOpen && !value) {
    return (
      <button
        type="button"
        className="button-ghost todo-add-trigger"
        onClick={() => {
          focusOnOpen.current = true;
          setOpened(true);
        }}
      >
        <ActionIcon name="add" />
        {t("todoAdd")}
      </button>
    );
  }

  return (
    <div className="todo-add-row">
      <span className="todo-toggle todo-toggle-ghost" aria-hidden="true" />
      <input
        ref={inputRef}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter") onAdd();
        }}
        placeholder={t("todoNewPlaceholder")}
        aria-label={t("todoNewPlaceholder")}
      />
      {children}
      <button type="button" className="button-primary" onClick={onAdd}>
        {t("todoAddSubmit")}
      </button>
    </div>
  );
}
