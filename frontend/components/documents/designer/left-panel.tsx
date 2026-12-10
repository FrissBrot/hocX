"use client";

// Linke Seitenleiste (Design 45feb388e3e2, Zustände 01/03/07): senkrechte Reiter Elemente, Struktur,
// Daten und Eigene in einer 60-px-Schiene, daneben der Inhalt. Eingeklappt bleibt nur die Schiene;
// ein Reiter klappt die Leiste wieder auf. Elemente als Kachelraster (Klick/Enter fügt an der
// Auswahl ein, mit der Maus ziehen); Struktur mit Zähler, Legende und Pfeiltasten-Navigation.

import { KeyboardEvent, PointerEventHandler, useId, useMemo, useState } from "react";
import { useDraggable } from "@dnd-kit/core";
import { useTranslations } from "next-intl";

import { isProtocolContent, ProtocolBlockList } from "@/components/documents/designer/block-appearance-panel";
import { accessHintKey } from "@/components/documents/designer/binding-options";
import { modeAllows, useDesigner } from "@/components/documents/designer/designer-context";
import { bindingLabel, groupBindings } from "@/components/documents/studio-labels";
import { StudioIcon, StudioIconName, nodeTypeIcon } from "@/components/documents/designer/studio-icons";
import { SearchInput } from "@/components/ui/search-input";
import { rovingKeyDown } from "@/lib/a11y/roving";
import type { BindingInfo, LibraryEntry, ReusableComponent } from "@/lib/documents/api";
import { Area, areaNodes, inlineSummary, moveWithinParent, TemplateNode, TextContent, updateNode } from "@/lib/documents/layout";

export type InsertSource = { kind: "library"; key: string } | { kind: "binding"; path: string } | { kind: "component"; id: string };

type Props = { onInsert: (source: InsertSource) => void };

function DraggableItem({ id, data, children, onActivate, label, disabled }: { id: string; data: InsertSource; children: React.ReactNode; onActivate: () => void; label: string; disabled?: boolean }) {
  const { setNodeRef, listeners, attributes, isDragging } = useDraggable({ id, data, disabled });
  return (
    <div className={isDragging ? "studio-palette-item studio-palette-item-dragging" : "studio-palette-item"} ref={setNodeRef}>
      <button type="button" className="studio-palette-button" onClick={onActivate} disabled={disabled} aria-label={label}>
        {children}
      </button>
      {!disabled && (
        <span className="studio-palette-drag" {...listeners} {...attributes} role="button" aria-label={label}>
          ⠿
        </span>
      )}
    </div>
  );
}

/** Kachel der Elementbibliothek: Klick/Enter fügt an der Auswahl ein (Tastatur-Alternative zum
 * Ziehen), mit der Maus lässt sich die Kachel auch auf die Arbeitsfläche ziehen. */
function ElementTile({ entry, onInsert, note }: { entry: LibraryEntry; onInsert: Props["onInsert"]; note: string }) {
  const t = useTranslations("documentStudio");
  const { editable } = useDesigner();
  const name = t(`library.entry.${entry.key}`);
  const { setNodeRef, listeners, isDragging } = useDraggable({ id: `lib|${entry.key}`, data: { kind: "library", key: entry.key } satisfies InsertSource, disabled: !editable });
  const help = [t(`library.help.${entry.key}`), note].filter(Boolean).join(" · ");
  return (
    <button
      ref={setNodeRef}
      type="button"
      className={["studio-tile", isDragging ? "studio-tile-dragging" : "", note ? "studio-tile-limited" : ""].filter(Boolean).join(" ")}
      title={help}
      aria-label={t("palette.insert", { name })}
      aria-description={help}
      disabled={!editable}
      onPointerDown={listeners?.onPointerDown as PointerEventHandler<HTMLButtonElement> | undefined}
      onClick={() => onInsert({ kind: "library", key: entry.key })}
    >
      <StudioIcon name={nodeTypeIcon(entry.node.type, entry.node.role as string | undefined)} size={20} />
      <span className="studio-tile-name">{name}</span>
    </button>
  );
}

function Palette({ onInsert }: Props) {
  const t = useTranslations("documentStudio");
  const { catalog, mode, capabilities, documentType, activeArea } = useDesigner();
  const [query, setQuery] = useState("");
  const needsProtocolOk = catalog.document_types.find((item) => item.key === documentType)?.needs_protocol ?? false;
  const inMaster = activeArea.startsWith("master:");
  const entries = catalog.library.filter((entry) => modeAllows(mode, entry.mode) && (!entry.master_only || inMaster));
  const filtered = entries.filter((entry) => !query.trim() || t(`library.entry.${entry.key}`).toLowerCase().includes(query.trim().toLowerCase()));
  const groups = useMemo(() => {
    const result: Record<string, LibraryEntry[]> = {};
    for (const entry of filtered) (result[entry.group] ??= []).push(entry);
    return result;
  }, [filtered]);
  const restricted = (entry: LibraryEntry) => (entry.access === "finance" && !capabilities.finance_data) || (entry.access === "writer" && !capabilities.personal_data);
  const noteFor = (entry: LibraryEntry) => [entry.needs_protocol && !needsProtocolOk ? t("fields.needsProtocol") : "", restricted(entry) ? t("fields.noPermission") : ""].filter(Boolean).join(" · ");
  return (
    <>
      <PanelHead title={t("left.components")} note={t("workspace.left.dragOrClick")} />
      <SearchInput value={query} onChange={setQuery} placeholder={t("palette.search")} />
      {Object.entries(groups).map(([group, items]) => (
        <section key={group} className="studio-palette-group" aria-label={t(`libraryGroup.${group}`)}>
          <h3 className="studio-palette-title">{t(`libraryGroup.${group}`)}</h3>
          <div className="studio-tile-grid">
            {items.map((entry) => (
              <ElementTile key={entry.key} entry={entry} onInsert={onInsert} note={noteFor(entry)} />
            ))}
          </div>
        </section>
      ))}
      {filtered.length === 0 && <p className="muted">{t("palette.noResults")}</p>}
    </>
  );
}

function PanelHead({ title, note }: { title: string; note?: string }) {
  return (
    <div className="studio-left-head">
      <strong>{title}</strong>
      {note ? <span className="muted">{note}</span> : null}
    </div>
  );
}

type Translator = ReturnType<typeof useTranslations>;

export function nodeLabel(t: Translator, tPdf: Translator, node: TemplateNode): string {
  if (node.name) return node.name;
  const text = inlineSummary((node.title ?? node.content) as TextContent | undefined, (key) => (tPdf.has(key) ? tPdf(key) : key), (path) => bindingLabel(t, path));
  if (text) return text.length > 40 ? `${text.slice(0, 40)}…` : text;
  if (node.type === "data_block") return t(`component.${node.component as string}`);
  return t(`nodeType.${node.type}`);
}

function TreeFlag({ icon, label, tone }: { icon: StudioIconName; label: string; tone?: "error" | "warning" }) {
  return (
    <span className={tone ? `studio-tree-flag studio-tree-flag-${tone}` : "studio-tree-flag"} title={label}>
      <StudioIcon name={icon} size={14} />
      <span className="visually-hidden">{label}</span>
    </span>
  );
}

function countNodes(nodes: TemplateNode[]): number {
  return nodes.reduce((sum, node) => sum + 1 + countNodes(node.children ?? []), 0);
}

/** Pfeil auf/ab wandert durch die Einträge des Baums und wählt sie (Alt+Pfeil bleibt «verschieben»). */
function treeKeyDown(event: KeyboardEvent<HTMLElement>) {
  if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
  if (!(event.target instanceof HTMLElement) || !event.target.matches(".studio-tree-name")) return;
  rovingKeyDown(event, { itemSelector: ".studio-tree-name", orientation: "vertical", onMove: (element) => element.click() });
}

function TreeItems({ nodes, depth }: { nodes: TemplateNode[]; depth: number }) {
  const t = useTranslations("documentStudio");
  const tPdf = useTranslations("documentPdf");
  const { selectedId, select, content, setContent, editable, diagnostics } = useDesigner();
  return (
    <ul className="studio-tree-list" role="group">
      {nodes.map((node) => {
        const issues = diagnostics.filter((item) => item.node_id === node.id);
        return (
          <li key={node.id} role="treeitem" aria-selected={selectedId === node.id} aria-level={depth + 1}>
            <div className={selectedId === node.id ? "studio-tree-row studio-tree-row-selected" : "studio-tree-row"}>
              <button type="button" className="studio-tree-name" onClick={() => select(node.id)}>
                <span className={node.enabled === false ? "studio-tree-label studio-tree-label-off" : "studio-tree-label"}>{nodeLabel(t, tPdf, node)}</span>
                {node.locked ? <TreeFlag icon="lock" label={t("structure.locked")} /> : null}
                {node.visible_if ? <TreeFlag icon="conditional" label={t("structure.conditional")} /> : null}
                {node.repeat ? <TreeFlag icon="repeat" label={t("structure.repeated")} /> : null}
                {node.enabled === false ? <TreeFlag icon="hidden" label={t("workspace.structure.hidden")} /> : null}
                {issues.length > 0 ? <TreeFlag icon="warning" label={t("structure.hasIssues")} tone={issues.some((item) => item.severity === "error") ? "error" : "warning"} /> : null}
              </button>
              {editable && (
                <span className="studio-tree-actions">
                  <button type="button" className="button-icon-soft button-icon-soft-sm" aria-label={node.enabled === false ? t("structure.show") : t("structure.hide")} onClick={() => setContent(updateNode(content, node.id, { enabled: node.enabled === false }))}>
                    {node.enabled === false ? "◌" : "●"}
                  </button>
                  <button type="button" className="button-icon-soft button-icon-soft-sm" aria-label={t("structure.moveUp")} onClick={() => setContent(moveWithinParent(content, node.id, -1))}>
                    ↑
                  </button>
                  <button type="button" className="button-icon-soft button-icon-soft-sm" aria-label={t("structure.moveDown")} onClick={() => setContent(moveWithinParent(content, node.id, 1))}>
                    ↓
                  </button>
                </span>
              )}
            </div>
            {node.children?.length ? <TreeItems nodes={node.children} depth={depth + 1} /> : null}
            {isProtocolContent(node) ? <ProtocolBlockList node={node} nested /> : null}
          </li>
        );
      })}
    </ul>
  );
}

function Structure() {
  const t = useTranslations("documentStudio");
  const { content, mode, setActiveArea, activeArea } = useDesigner();
  const areas: { area: Area; label: string }[] = [{ area: "body", label: t("canvas.body") }];
  if (content.title_page.enabled) areas.unshift({ area: "title_page", label: t("canvas.titlePage") });
  if (modeAllows(mode, "advanced")) {
    for (const master of content.masters) {
      const name = content.masters.length > 1 ? ` · ${master.name || master.id}` : "";
      if (master.header) areas.push({ area: `master:${master.id}:header`, label: `${t("canvas.header")}${name}` });
      if (master.footer) areas.push({ area: `master:${master.id}:footer`, label: `${t("canvas.footer")}${name}` });
      if (modeAllows(mode, "expert")) areas.push({ area: `master:${master.id}:background`, label: `${t("canvas.background")}${name}` });
    }
  }
  const count = areas.reduce((sum, { area }) => sum + countNodes(areaNodes(content, area)), 0);
  return (
    <>
      <PanelHead title={t("structure.title")} note={t("workspace.structure.count", { count })} />
      <div className="studio-tree" role="tree" aria-label={t("structure.title")} onKeyDown={treeKeyDown}>
        {areas.map(({ area, label }) => (
          <section key={area} className="studio-tree-area">
            <button type="button" className={activeArea === area ? "studio-tree-area-title studio-tree-area-title-active" : "studio-tree-area-title"} onClick={() => setActiveArea(area)}>
              {label}
            </button>
            {areaNodes(content, area).length === 0 ? <p className="field-help">{t("structure.empty")}</p> : <TreeItems nodes={areaNodes(content, area)} depth={0} />}
          </section>
        ))}
      </div>
      <ul className="studio-tree-legend" aria-label={t("workspace.structure.legend")}>
        <li><StudioIcon name="conditional" size={14} />{t("workspace.structure.legendConditional")}</li>
        <li><StudioIcon name="repeat" size={14} />{t("workspace.structure.legendRepeated")}</li>
        <li><StudioIcon name="hidden" size={14} />{t("workspace.structure.legendHidden")}</li>
        <li><StudioIcon name="warning" size={14} />{t("workspace.structure.legendIssue")}</li>
        <li><StudioIcon name="lock" size={14} />{t("workspace.structure.legendLocked")}</li>
      </ul>
      <p className="field-help">{t("workspace.structure.keys")}</p>
    </>
  );
}

function DataSources({ onInsert }: Props) {
  const t = useTranslations("documentStudio");
  const { catalog, capabilities, editable, documentType } = useDesigner();
  const needsProtocolOk = catalog.document_types.find((item) => item.key === documentType)?.needs_protocol ?? false;
  const groups = groupBindings(catalog.bindings.filter((binding) => binding.type !== "bool"));
  const restricted = (binding: BindingInfo) => (binding.access === "finance" && !capabilities.finance_data) || (binding.access === "writer" && !capabilities.personal_data);
  return (
    <>
      <PanelHead title={t("left.data")} />
      <p className="field-help">{t("data.help")}</p>
      {Object.entries(groups).map(([group, bindings]) => (
        <section key={group} className="studio-palette-group" aria-label={t(`bindingGroup.${group}`)}>
          <h3 className="studio-palette-title">{t(`bindingGroup.${group}`)}</h3>
          <div className="studio-palette-list">
            {bindings.map((binding) => (
              <DraggableItem
                key={binding.path}
                id={`bind|${binding.path}`}
                data={{ kind: "binding", path: binding.path }}
                onActivate={() => onInsert({ kind: "binding", path: binding.path })}
                label={t("palette.insert", { name: bindingLabel(t, binding.path) })}
                disabled={!editable || restricted(binding)}
              >
                <span className="studio-palette-name">{bindingLabel(t, binding.path)}</span>
                <span className="studio-palette-help">
                  {t(`bindingType.${binding.type}`)}
                  {binding.needs_protocol && !needsProtocolOk ? ` · ${t("fields.needsProtocol")}` : ""}
                  {restricted(binding) ? ` · ${t("fields.noPermission")}` : ""}
                  {accessHintKey(binding.access) ? ` · ${t(accessHintKey(binding.access)!)}` : ""}
                </span>
              </DraggableItem>
            ))}
          </div>
        </section>
      ))}
    </>
  );
}

function Reusable({ onInsert }: Props) {
  const t = useTranslations("documentStudio");
  const { components, editable } = useDesigner();
  return (
    <>
      <PanelHead title={t("left.reusable")} />
      {components.length === 0 ? <p className="field-help">{t("components.emptyHelp")}</p> : <p className="field-help">{t("componentUsage.panelHelp")}</p>}
      <div className="studio-palette-list">
        {components.map((component: ReusableComponent) => (
          <DraggableItem key={component.id} id={`comp|${component.id}`} data={{ kind: "component", id: component.id }} onActivate={() => onInsert({ kind: "component", id: component.id })} label={t("palette.insert", { name: component.name })} disabled={!editable}>
            <span className="studio-palette-name">{component.name}</span>
            <span className="studio-palette-help">
              {t("componentUsage.line", { kind: component.description ?? t(`nodeType.${component.node.type}`), count: component.usage_count ?? 0 })}
            </span>
          </DraggableItem>
        ))}
      </div>
    </>
  );
}

type LeftTab = "components" | "structure" | "data" | "reusable";

export function LeftPanel({ onInsert, open, onOpenChange }: Props & { open: boolean; onOpenChange: (open: boolean) => void }) {
  const t = useTranslations("documentStudio");
  const { mode } = useDesigner();
  const [tab, setTab] = useState<LeftTab>("components");
  const baseId = useId();
  const tabs: { id: LeftTab; label: string; icon: StudioIconName }[] = [
    { id: "components", label: t("left.components"), icon: "elements" },
    { id: "structure", label: t("left.structure"), icon: "structure" },
    { id: "data", label: t("left.data"), icon: "data" },
    ...(modeAllows(mode, "advanced") ? [{ id: "reusable" as const, label: t("left.reusable"), icon: "own" as const }] : []),
  ];
  const active = tabs.find((item) => item.id === tab) ?? tabs[0];
  const tabId = (id: LeftTab) => `${baseId}-tab-${id}`;
  const panelId = `${baseId}-panel`;
  return (
    <aside className={open ? "studio-left" : "studio-left studio-left-collapsed"} aria-label={t("left.title")}>
      <div className="studio-rail">
        <div
          className="studio-rail-tabs"
          role="tablist"
          aria-orientation="vertical"
          aria-label={t("left.title")}
          onKeyDown={(event) => rovingKeyDown(event, { itemSelector: '[role="tab"]', orientation: "vertical", onMove: (element) => element.dataset.tabId && setTab(element.dataset.tabId as LeftTab) })}
        >
          {tabs.map((item) => (
            <button
              key={item.id}
              id={tabId(item.id)}
              type="button"
              role="tab"
              data-tab-id={item.id}
              className={item.id === active.id && open ? "studio-rail-item studio-rail-item-active" : "studio-rail-item"}
              aria-selected={item.id === active.id}
              aria-controls={open ? panelId : undefined}
              tabIndex={item.id === active.id ? 0 : -1}
              title={item.label}
              onClick={() => {
                setTab(item.id);
                if (!open) onOpenChange(true);
              }}
            >
              <StudioIcon name={item.icon} />
              <span>{item.label}</span>
            </button>
          ))}
        </div>
        <button type="button" className="studio-rail-item studio-rail-toggle" aria-expanded={open} aria-label={open ? t("workspace.left.collapse") : t("workspace.left.expand")} title={open ? t("workspace.left.collapse") : t("workspace.left.expand")} onClick={() => onOpenChange(!open)}>
          <StudioIcon name={open ? "collapseLeft" : "collapseRight"} />
        </button>
      </div>
      {open ? (
        <div className="studio-left-body" role="tabpanel" id={panelId} aria-labelledby={tabId(active.id)}>
          {active.id === "components" ? <Palette onInsert={onInsert} /> : null}
          {active.id === "structure" ? <Structure /> : null}
          {active.id === "data" ? <DataSources onInsert={onInsert} /> : null}
          {active.id === "reusable" ? <Reusable onInsert={onInsert} /> : null}
        </div>
      ) : null}
    </aside>
  );
}
