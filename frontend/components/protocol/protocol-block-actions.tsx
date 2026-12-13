"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { MenuItem, MenuSection, Popover } from "@/components/ui/popover";
import { SearchInput } from "@/components/ui/search-input";

// Blöcke im Protokoll-Editor (1.16, Design «Blöcke im Protokoll-Editor»): Kennzeichnung der Herkunft
// und das Menü «Block hinzufügen». Einstellungen und Rückfragen liegen im Editor bzw. im nachgeladenen
// Dialog (protocol-block-settings.tsx).

/** Im Editor anlegbare Typen (Backend: protocol_block_service.EDITOR_BLOCK_TYPES). */
export const EDITOR_BLOCK_TYPES = ["text", "todo", "image", "event_list"] as const;
export type EditorBlockType = (typeof EDITOR_BLOCK_TYPES)[number];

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
};

/** «Block hinzufügen» am Ende eines Traktandums: Suche, Gruppen «Inhalt» und «Aus hocX», Hinweis
 * auf die Typen, die nur in der Vorlage entstehen. */
export function AddBlockMenu({ elementTitle, templateHref, onAdd, disabled = false }: AddBlockMenuProps) {
  const t = useTranslations("protocols.editor.blocks");
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const anchorRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  const entries: { type: EditorBlockType; group: "content" | "hocx"; label: string; hint: string }[] = [
    { type: "text", group: "content", label: t("type.text"), hint: t("typeHint.text") },
    { type: "todo", group: "content", label: t("type.todo"), hint: t("typeHint.todo") },
    { type: "image", group: "content", label: t("type.image"), hint: t("typeHint.image") },
    { type: "event_list", group: "hocx", label: t("type.event_list"), hint: t("typeHint.event_list") },
  ];
  const needle = query.trim().toLowerCase();
  const visible = needle ? entries.filter((entry) => `${entry.label} ${entry.hint}`.toLowerCase().includes(needle)) : entries;

  function choose(type: EditorBlockType) {
    setOpen(false);
    setQuery("");
    onAdd(type);
  }

  function renderGroup(group: "content" | "hocx", label: string) {
    const items = visible.filter((entry) => entry.group === group);
    if (!items.length) return null;
    return (
      <MenuSection label={label}>
        {items.map((entry) => (
          <MenuItem key={entry.type} onSelect={() => choose(entry.type)}>
            <span className="protocol-add-block-item">
              <strong>{entry.label}</strong>
              <span className="muted">{entry.hint}</span>
            </span>
          </MenuItem>
        ))}
      </MenuSection>
    );
  }

  return (
    <div className="protocol-add-block" ref={anchorRef}>
      <button
        type="button"
        className="button-secondary button-ghost"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={t("addAria", { title: elementTitle })}
        disabled={disabled}
        onClick={() => setOpen((value) => !value)}
      >
        + {t("add")}
      </button>
      <Popover
        open={open}
        onOpenChange={(next) => { setOpen(next); if (!next) setQuery(""); }}
        anchorRef={anchorRef}
        role="dialog"
        label={t("add")}
        className="protocol-add-block-menu"
        initialFocus="first"
      >
        <div className="menu">
          <SearchInput
            ref={searchRef}
            value={query}
            onChange={setQuery}
            placeholder={t("search")}
            onKeyDown={(event) => {
              if (event.key === "Enter" && visible.length > 0) {
                event.preventDefault();
                choose(visible[0].type);
              }
            }}
          />
          {renderGroup("content", t("groupContent"))}
          {renderGroup("hocx", t("groupHocx"))}
          {visible.length === 0 ? <p className="muted protocol-add-block-note">{t("noMatch")}</p> : null}
          <p className="field-help protocol-add-block-note">
            {t("templateOnly")}
            {templateHref ? <> <a href={templateHref}>{t("openTemplate")}</a></> : null}
          </p>
        </div>
      </Popover>
    </div>
  );
}
