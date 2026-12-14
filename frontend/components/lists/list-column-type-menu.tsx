"use client";

// Datentyp einer Listenspalte im Dialog «Liste bearbeiten» (1.13): Knopf mit Symbol und Typname,
// Menü mit Symbol und Kurzerklärung je Typ. Tastatur über Popover (menuitemradio, Pfeile, Escape)
// und menuButtonKeyDown (Pfeil runter öffnet).
import { useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ListValueTypeIcon } from "@/components/lists/list-value-type-icon";
import { MenuSection, menuButtonKeyDown, Popover } from "@/components/ui/popover";
import { CONTENT_TYPES, REFERENCE_TYPES } from "@/lib/fields/field-values";
import type { StructuredListValueType } from "@/types/api";

/** Zwei Gruppen (1.17): «Inhalt» (Text, Zahl, Datum, Auswahl, Ja/Nein) und «Verknüpfung». */
export const LIST_VALUE_TYPE_GROUPS: { key: "content" | "reference"; types: StructuredListValueType[] }[] = [
  { key: "content", types: CONTENT_TYPES },
  { key: "reference", types: REFERENCE_TYPES },
];

export function ListColumnTypeMenu({
  value,
  label,
  saved,
  onChange,
}: {
  value: StructuredListValueType;
  /** Zugänglicher Name des Knopfs, z. B. «Datentyp von Spalte 2» */
  label: string;
  /** Spalte existiert schon: ein anderer Typ leert die Werte (Hinweis im Menü) */
  saved: boolean;
  onChange: (type: StructuredListValueType) => void;
}) {
  const t = useTranslations("lists");
  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLDivElement>(null);
  return (
    <div className="list-type-menu" ref={anchorRef}>
      <button
        type="button"
        className="list-type-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`${label}: ${t(`valueTypes.${value}`)}`}
        onClick={() => setOpen((current) => !current)}
        onKeyDown={menuButtonKeyDown(open, setOpen)}
      >
        <ListValueTypeIcon type={value} />
        <span className="list-type-trigger-label">{t(`valueTypes.${value}`)}</span>
        <span className="list-type-trigger-chevron" aria-hidden="true">▾</span>
      </button>
      <Popover open={open} onOpenChange={setOpen} anchorRef={anchorRef} className="list-type-popover" label={label}>
        <>
          {LIST_VALUE_TYPE_GROUPS.map((group) => (
            <MenuSection key={group.key} label={t(`typeGroups.${group.key}`)}>
          {group.types.map((type) => (
            <button
              key={type}
              type="button"
              role="menuitemradio"
              aria-checked={type === value}
              className={`list-type-option${type === value ? " list-type-option-selected" : ""}`}
              onClick={() => {
                setOpen(false);
                if (type !== value) onChange(type);
              }}
            >
              <span className="list-type-option-icon"><ListValueTypeIcon type={type} /></span>
              <span className="list-type-option-text">
                <span className="list-type-option-title">{t(`valueTypes.${type}`)}</span>
                <span className="list-type-option-help">{t(`valueTypeHelp.${type}`)}</span>
              </span>
              {type === value ? <span className="list-type-option-check" aria-hidden="true">✓</span> : null}
            </button>
          ))}
            </MenuSection>
          ))}
          {saved ? <p className="list-type-note">{t("columns.typeChangeMenuNote")}</p> : null}
        </>
      </Popover>
    </div>
  );
}
