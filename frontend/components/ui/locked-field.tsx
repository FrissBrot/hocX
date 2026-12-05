"use client";

import { useId, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";

type Props = {
  /** Feldname wie beim bearbeitbaren Feld (z. B. «Vorname») */
  label: ReactNode;
  /** Angezeigter Wert (bereits formatiert, z. B. Datum als TT.MM.JJJJ); leer → «Keine Angabe» */
  value: string | null | undefined;
  /** id des sichtbaren Hinweises mit dem Sperrgrund («Verwaltet über jubla.db», fehlendes Recht,
   * verifizierter Name). Screenreader lesen ihn als Beschreibung des Feldes vor. */
  reasonId: string;
  /** Zusatz neben dem Feldnamen (z. B. Badge «Login») */
  labelAside?: ReactNode;
  className?: string;
  testId?: string;
};

/**
 * Gesperrtes Feld (1.13.1): Wert, den hocX zeigt, hier aber nicht ändern lässt (Datenhoheit
 * hitobito, fehlendes Recht, verifizierter Name). Bewusst kein `<input readOnly>`: das wäre
 * anklickbar, fokussierbar und sähe bearbeitbar aus. Stattdessen statischer, markierbarer Text
 * mit Schloss in gedämpfter Fläche, ausserhalb der Tab-Reihenfolge. Für Screenreader eine Gruppe
 * mit Feldname, Wert, «gesperrt» und dem Sperrgrund als Beschreibung (DESIGN.md Abschnitt 4).
 */
export function LockedField({ label, value, reasonId, labelAside, className, testId }: Props) {
  const t = useTranslations("common.lockedField");
  const labelId = useId();
  const text = value?.trim() ? value : null;
  return (
    <div
      className={className ? `field-stack locked-field ${className}` : "field-stack locked-field"}
      role="group"
      aria-labelledby={labelId}
      aria-describedby={reasonId}
      data-locked-field=""
      data-testid={testId}
    >
      {labelAside ? (
        <div className="locked-field-head">
          <span className="field-label" id={labelId}>{label}</span>
          {labelAside}
        </div>
      ) : (
        <span className="field-label" id={labelId}>{label}</span>
      )}
      <div className="locked-field-value">
        <span className={text ? "locked-field-text" : "locked-field-text locked-field-empty"}>{text ?? t("empty")}</span>
        <ActionIcon name="lock" className="locked-field-icon" width={14} height={14} />
        <span className="visually-hidden">{t("locked")}</span>
      </div>
    </div>
  );
}
