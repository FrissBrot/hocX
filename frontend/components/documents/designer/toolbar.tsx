"use client";

// Werkzeugleiste des Studios (Design 45feb388e3e2, P1): Brotkrumen «Bibliothek › Name», Status mit
// Speicherstand, in der Mitte die Ansicht (Gestalten/Geteilt/Vorschau) bzw. im Modus «Einfach» der
// Moduswechsel, rechts Rückgängig/Wiederholen, Schalter für die linke und rechte Leiste, Menü ⋯,
// Speichern und Veröffentlichen. Seitenformat/Ausrichtung stehen in «Dokument › Seite», der Zoom in
// der Zoomleiste unten (zoom-bar.tsx).

import { useTranslations } from "next-intl";
import { useShortcutLabel } from "@/lib/search/shortcuts";

import { StudioIcon } from "@/components/documents/designer/studio-icons";
import type { EditorMode } from "@/components/documents/designer/toolbar-types";
import { ActionMenu, ActionMenuItem } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { SegmentedControl } from "@/components/ui/segmented-control";

export type SaveState = "saved" | "dirty" | "saving" | "conflict" | "error";
export type ViewMode = "design" | "split" | "preview";

type Props = {
  name: string;
  onRename: (name: string) => void;
  editable: boolean;
  saveState: SaveState;
  onSave: () => void;
  canUndo: boolean;
  canRedo: boolean;
  onUndo: () => void;
  onRedo: () => void;
  mode: EditorMode;
  onModeChange: (mode: EditorMode) => void;
  view: ViewMode;
  onViewChange: (view: ViewMode) => void;
  status: "draft" | "published" | "unpublished";
  canPublish: boolean;
  onPublish: () => void;
  onDiscard: (() => void) | null;
  // Fehlt im Vorlagen-Editor (eingebetteter Designer)
  onBack?: () => void;
  errorCount: number;
  /** Leisten-Schalter (nur Modus «Erweitert»; im Modus «Einfach» gibt es keine Seitenleisten) */
  panels?: { left: boolean; right: boolean; onToggleLeft: () => void; onToggleRight: () => void };
};

export function Toolbar(props: Props) {
  const t = useTranslations("documentStudio");
  const shortcut = useShortcutLabel();
  const { editable, mode } = props;
  const simple = mode === "simple";

  // Menü ⋯: in P1 nur die bisherigen Aktionen (Moduswechsel, Entwurf verwerfen); Revisionen,
  // Zuweisungen, Tastenkürzel usw. folgen mit P2.
  const menuItems: ActionMenuItem[] = [];
  if (!simple) menuItems.push({ label: t("workspace.menu.modeSimple"), onClick: () => props.onModeChange("simple") });
  if (props.onDiscard) menuItems.push({ label: t("toolbar.discard"), onClick: props.onDiscard, danger: true, separatorBefore: menuItems.length > 0 });

  return (
    <header className="studio-toolbar" aria-label={t("toolbar.title")}>
      <div className="studio-toolbar-doc">
        <nav className="studio-crumbs" aria-label={t("workspace.breadcrumb")}>
          {props.onBack ? (
            <>
              <button type="button" className="button-ghost studio-crumb-back" aria-label={t("toolbar.back")} title={t("toolbar.back")} onClick={props.onBack}>
                <StudioIcon name="back" size={16} />
                <span>{t("workspace.library")}</span>
              </button>
              <span className="studio-crumb-sep" aria-hidden="true">›</span>
            </>
          ) : null}
          <input className="studio-toolbar-name" value={props.name} maxLength={160} aria-label={t("toolbar.name")} disabled={!editable} onChange={(event) => props.onRename(event.target.value)} />
        </nav>
        <div className="studio-toolbar-status">
          {props.status === "draft" && <Badge variant="warning">{t("toolbar.statusDraft")}</Badge>}
          {props.status === "published" && <Badge variant="success">{t("toolbar.statusPublished")}</Badge>}
          {props.status === "unpublished" && <Badge variant="neutral">{t("toolbar.statusUnpublished")}</Badge>}
          <span className={props.saveState === "conflict" || props.saveState === "error" ? "studio-save-state studio-save-state-bad" : "studio-save-state"} aria-live="polite">
            {t(`toolbar.saveState.${props.saveState}`)}
          </span>
        </div>
      </div>

      <div className="studio-toolbar-mid">
        {simple ? (
          <SegmentedControl<EditorMode>
            aria-label={t("toolbar.mode")}
            className="studio-toolbar-segment"
            value={mode}
            onChange={props.onModeChange}
            options={(["simple", "advanced"] as const).map((value) => ({ value, label: t(`mode.${value}`) }))}
          />
        ) : (
          <SegmentedControl<ViewMode>
            aria-label={t("toolbar.view")}
            className="studio-toolbar-segment"
            value={props.view}
            onChange={props.onViewChange}
            options={(["design", "split", "preview"] as const).map((value) => ({ value, label: t(`workspace.view.${value}`) }))}
          />
        )}
      </div>

      <div className="studio-toolbar-actions">
        <button type="button" className="button-ghost button-icon" aria-label={t("toolbar.undo")} title={t("toolbar.undoShortcut", { shortcut: shortcut("Z") })} disabled={!props.canUndo || !editable} onClick={props.onUndo}>
          <StudioIcon name="undo" />
        </button>
        <button type="button" className="button-ghost button-icon" aria-label={t("toolbar.redo")} title={t("toolbar.redoShortcut", { shortcut: shortcut("Y") })} disabled={!props.canRedo || !editable} onClick={props.onRedo}>
          <StudioIcon name="redo" />
        </button>
        {props.panels ? (
          <>
            <span className="studio-toolbar-divider" aria-hidden="true" />
            <button type="button" className="button-ghost button-icon" aria-label={t("workspace.leftPanel")} title={t("workspace.leftPanel")} aria-pressed={props.panels.left} onClick={props.panels.onToggleLeft}>
              <StudioIcon name="panelLeft" />
            </button>
            <button type="button" className="button-ghost button-icon" aria-label={t("workspace.rightPanel")} title={t("workspace.rightPanel")} aria-pressed={props.panels.right} onClick={props.panels.onToggleRight}>
              <StudioIcon name="panelRight" />
            </button>
          </>
        ) : null}
        {menuItems.length > 0 ? <ActionMenu items={menuItems} ariaLabel={t("workspace.menu.label")} icon={<StudioIcon name="more" />} /> : null}
        <span className="studio-toolbar-divider" aria-hidden="true" />
        {editable && (
          <button type="button" className="button-ghost" onClick={props.onSave} disabled={props.saveState === "saving" || props.saveState === "saved"}>
            {t("toolbar.save")}
          </button>
        )}
        {props.canPublish && (
          <button type="button" className="button-primary" onClick={props.onPublish} disabled={props.saveState !== "saved" || props.status !== "draft"} title={props.errorCount ? t("toolbar.publishBlocked", { count: props.errorCount }) : undefined}>
            {t("toolbar.publish")}
          </button>
        )}
      </div>
    </header>
  );
}
