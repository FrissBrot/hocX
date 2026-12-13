"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { ProtocolInlineTitle } from "@/components/protocol/protocol-inline-title";

type Props = {
  elementId: string;
  number: number;
  title: string;
  /** Titel laut Vorlage, wenn im Protokoll umbenannt (API template_title) */
  templateTitle?: string | null;
  hidden: boolean;
  /** Umbenennen/Ausblenden erlaubt (bearbeitbar, nicht «Sitzungsnotizen») */
  canRename: boolean;
  canToggleHidden: boolean;
  onRename: (elementId: string, title: string) => Promise<boolean>;
  onToggleHidden: (elementId: string, visible: boolean) => void;
  children?: React.ReactNode;
};

/**
 * Kopf eines Punkts im Dokument: Nummer, Titel (Serif) und Hinweise. Mit Recht lässt sich der Titel
 * per Klick, Enter oder F2 am Ort bearbeiten (ProtocolInlineTitle), das Menü bietet Umbenennen und
 * Aus-/Einblenden.
 * Änderungen gelten nur in diesem Protokoll - in die Vorlage kommen sie erst über den Dialog beim
 * Abschliessen.
 */
export function ProtocolSectionTitle({ elementId, number, title, templateTitle, hidden, canRename, canToggleHidden, onRename, onToggleHidden, children }: Props) {
  const t = useTranslations("protocols.editor.section");
  const tPoint = useTranslations("protocols");
  const [editing, setEditing] = useState(false);

  const items: ActionMenuItem[] = [
    ...(canRename ? [{ label: t("rename"), onClick: () => setEditing(true) }] : []),
    ...(canToggleHidden ? [{ label: hidden ? t("show") : t("hide"), onClick: () => onToggleHidden(elementId, hidden) }] : []),
  ];

  return (
    <header className="protocol-doc-section-head">
      <span className="protocol-doc-section-number num" aria-hidden="true">{String(number).padStart(2, "0")}</span>
      <ProtocolInlineTitle
        title={title}
        canEdit={canRename}
        editing={editing}
        onEditingChange={setEditing}
        onSave={(next) => onRename(elementId, next)}
        inputClassName="protocol-doc-section-title-input"
        inputLabel={t("renameLabel")}
        triggerLabel={t("editTitle", { title })}
        wrap={(content) => (
          <h2 className="protocol-doc-section-title" id={`protocol-element-title-${elementId}`}>
            <span className="visually-hidden">{tPoint("elementPointNumber", { number })} </span>
            {content}
          </h2>
        )}
      >
        {title}
      </ProtocolInlineTitle>
      {templateTitle ? <span title={t("renamedTitle", { title: templateTitle })}><Badge variant="neutral">{t("renamed")}</Badge></span> : null}
      {hidden ? <Badge variant="warning">{t("hiddenBadge")}</Badge> : null}
      {children}
      {items.length && !editing ? (
        <span className="protocol-doc-section-menu">
          <ActionMenu ariaLabel={t("menu", { title })} items={items} triggerClassName="button-ghost button-icon protocol-doc-section-menu-trigger" />
        </span>
      ) : null}
    </header>
  );
}
