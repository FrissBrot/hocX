"use client";

import "@/app/styles/editor-popups.css";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon, type ActionIconKey } from "@/components/ui/action-icons";
import { MenuItem, MenuSection } from "@/components/ui/popover";
import { SearchInput } from "@/components/ui/search-input";
import type { EditorBlockType } from "@/lib/protocol/block-kind";

// Inhalt des Menüs «Block hinzufügen» (Blöcke im Protokoll-Editor, 1.16): Suche, Gruppen «Inhalt»
// und «Aus hocX», Hinweis auf die Typen, die nur in der Vorlage entstehen. Lädt erst beim ersten
// Öffnen (protocol-block-actions.tsx, Budget der Protokollseite). 1.17: Symbol je Blocktyp.

const ICONS: Record<EditorBlockType, ActionIconKey> = {
  text: "protocol", todo: "task", image: "image", event_link: "link", event_list: "calendar", list: "list", people: "people",
};

export function AddBlockMenuBody({ templateHref, onChoose }: { templateHref: string | null; onChoose: (type: EditorBlockType) => void }) {
  const t = useTranslations("protocols.editor.blocks");
  const [query, setQuery] = useState("");
  const entries: { type: EditorBlockType; group: "content" | "hocx"; label: string; hint: string }[] = [
    { type: "text", group: "content", label: t("type.text"), hint: t("typeHint.text") },
    { type: "todo", group: "content", label: t("type.todo"), hint: t("typeHint.todo") },
    { type: "image", group: "content", label: t("type.image"), hint: t("typeHint.image") },
    { type: "event_link", group: "hocx", label: t("type.event_link"), hint: t("typeHint.event_link") },
    { type: "event_list", group: "hocx", label: t("type.event_list"), hint: t("typeHint.event_list") },
    { type: "list", group: "hocx", label: t("type.list"), hint: t("typeHint.list") },
    { type: "people", group: "hocx", label: t("type.people"), hint: t("typeHint.people") },
  ];
  const needle = query.trim().toLowerCase();
  const visible = needle ? entries.filter((entry) => `${entry.label} ${entry.hint}`.toLowerCase().includes(needle)) : entries;

  function renderGroup(group: "content" | "hocx", label: string) {
    const items = visible.filter((entry) => entry.group === group);
    if (!items.length) return null;
    return (
      <MenuSection label={label}>
        {items.map((entry) => (
          <MenuItem key={entry.type} onSelect={() => onChoose(entry.type)}>
            <span className="protocol-add-block-item">
              {entry.type === "people" ? (
                <span className="protocol-add-block-icon" aria-hidden="true" data-help-id="protocols.block.people"><ActionIcon name={ICONS[entry.type]} /></span>
              ) : (
                <span className="protocol-add-block-icon" aria-hidden="true"><ActionIcon name={ICONS[entry.type]} /></span>
              )}
              <strong>{entry.label}</strong>
              <span className="muted">{entry.hint}</span>
            </span>
          </MenuItem>
        ))}
      </MenuSection>
    );
  }

  return (
    <div className="menu">
      <SearchInput
        autoFocus
        value={query}
        onChange={setQuery}
        placeholder={t("search")}
        onKeyDown={(event) => {
          if (event.key === "Enter" && visible.length > 0) {
            event.preventDefault();
            onChoose(visible[0].type);
          }
        }}
      />
      {renderGroup("content", t("groupContent"))}
      {renderGroup("hocx", t("groupHocx"))}
      {visible.length === 0 ? <p className="muted protocol-add-block-note">{t("noMatch")}</p> : null}
      <p className="field-help protocol-add-block-note">
        <ActionIcon name="lock" />
        <span>
          {t("templateOnly")}
          {templateHref ? <> <a href={templateHref}>{t("openTemplate")}</a></> : null}
        </span>
      </p>
    </div>
  );
}
