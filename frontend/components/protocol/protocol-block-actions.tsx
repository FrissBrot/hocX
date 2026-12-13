"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { Popover } from "@/components/ui/popover";
import type { EditorBlockType } from "@/lib/protocol/block-kind";

// Blöcke im Protokoll-Editor (1.16, Design «Blöcke im Protokoll-Editor»): Kennzeichnung der Herkunft
// und das Menü «Block hinzufügen». Einstellungen und Rückfragen liegen im Editor bzw. im nachgeladenen
// Dialog (protocol-block-settings.tsx).

// Im Editor anlegbare Arten (Backend: protocol_block_service.EDITOR_BLOCK_TYPES)
export { EDITOR_BLOCK_TYPES, type EditorBlockType } from "@/lib/protocol/block-kind";

/** «nur in diesem Protokoll» bzw. «aus der Vorlage · angepasst»; Vorlagen-Blöcke ohne Anpassung: nichts. */
export function BlockOriginBadge({ origin, customized }: { origin?: string; customized?: boolean }) {
  const t = useTranslations("protocols.editor.blocks");
  if (origin === "protocol") return <Badge variant="info" className="protocol-block-origin">{t("originProtocol")}</Badge>;
  if (customized) return <Badge variant="neutral" className="protocol-block-origin">{t("originCustomized")}</Badge>;
  return null;
}

type AddBlockMenuProps = {
  /** Titel des Traktandums (Beschriftung für Screenreader). */
  elementTitle: string;
  templateHref: string | null;
  onAdd: (type: EditorBlockType) => void;
  disabled?: boolean;
  /** «+» zwischen zwei Blöcken (kompakt) statt «Block hinzufügen» am Ende */
  between?: boolean;
  /** Von aussen geöffnet (Taste «/» im leeren Text); ohne: eigener Zustand */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
};

type MenuBodyComponent = typeof import("@/components/protocol/protocol-add-block-menu").AddBlockMenuBody;

/** «Block hinzufügen» am Ende eines Traktandums bzw. «+» zwischen Blöcken: Suche, Gruppen «Inhalt»
 * und «Aus hocX», Hinweis auf die Typen, die nur in der Vorlage entstehen. */
export function AddBlockMenu({ elementTitle, templateHref, onAdd, disabled = false, between = false, open: openProp, onOpenChange }: AddBlockMenuProps) {
  const t = useTranslations("protocols.editor.blocks");
  const [ownOpen, setOwnOpen] = useState(false);
  const open = openProp ?? ownOpen;
  const setOpen = (value: boolean) => {
    setOwnOpen(value);
    onOpenChange?.(value);
  };
  // Inhalt des Menüs (Suche, Gruppen) lädt erst beim ersten Öffnen (Budget der Protokollseite)
  const [Body, setBody] = useState<MenuBodyComponent | null>(null);
  useEffect(() => {
    if (open && !Body) void import("@/components/protocol/protocol-add-block-menu").then((loaded) => setBody(() => loaded.AddBlockMenuBody));
  }, [open, Body]);
  const anchorRef = useRef<HTMLDivElement>(null);

  return (
    <div className={between ? "protocol-add-block protocol-add-block-between" : "protocol-add-block"} ref={anchorRef}>
      <button
        type="button"
        className={between ? "button-icon-soft button-icon-soft-sm protocol-add-block-plus" : "button-secondary button-ghost"}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={t(between ? "insertAria" : "addAria", { title: elementTitle })}
        disabled={disabled}
        onClick={() => setOpen(!open)}
      >
        {between ? "+" : <>+ {t("add")} <kbd className="protocol-add-block-key" aria-hidden="true">/</kbd></>}
      </button>
      <Popover
        open={open}
        onOpenChange={setOpen}
        anchorRef={anchorRef}
        role="dialog"
        label={t("add")}
        className="protocol-add-block-menu"
        initialFocus="first"
      >
        {Body ? (
          <Body
            templateHref={templateHref}
            onChoose={(type) => {
              setOpen(false);
              onAdd(type);
            }}
          />
        ) : null}
      </Popover>
    </div>
  );
}
