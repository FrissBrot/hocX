"use client";

// Modus «Einfach» des Dokument-Designers: links eine Schiene mit den Reitern Design, Inhalt und Seite
// (Designer direkt gestalten D1, 1.15; vorher drei aufklappbare Schritte), rechts die PDF-Vorschau als
// Arbeitsfläche - ein Klick auf einen Bereich öffnet den Reiter «Inhalt» mit dem passenden Baustein.
// Bearbeitet dieselbe Vorlage wie «Erweitert» (Knoten der obersten Ebene, Brand-Übersteuerungen der
// Vorlage), beschrieben in backend/app/documents/simple.py. Knoten, die der Einfach-Modus nicht kennt,
// bleiben als «Eigener Bereich» erhalten (Ein/Aus, Reihenfolge). Abschnitte lassen sich ziehen; die
// Tastatur-Alternative ist Alt+Pfeil auf dem Namen bzw. die Pfeilknöpfe (ReorderButtons).

import { DragEvent, useId, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { AppearanceEditor } from "@/components/documents/appearance-editor";
import { ContextBar, MASTER_PREFIX, SOURCE_PREFIX } from "@/components/documents/designer/context-bar";
import { AssetPicker } from "@/components/documents/asset-picker";
import { isProtocolContent } from "@/components/documents/designer/block-appearance-panel";
import { useDesigner } from "@/components/documents/designer/designer-context";
import { HeaderFooterSettings, SwitchRow } from "@/components/documents/designer/header-footer-settings";
import { PreviewPanel } from "@/components/documents/designer/preview-panel";
import { nodeTypeIcon, StudioIcon, StudioIconName } from "@/components/documents/designer/studio-icons";
import { ColorInput, normalizeHex } from "@/components/ui/color-input";
import { ReorderButtons } from "@/components/ui/reorder-buttons";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { useConfirm } from "@/contexts/confirm-context";
import { announce } from "@/lib/a11y/announce";
import { reorderKeyDown } from "@/lib/a11y/reorder";
import { rovingKeyDown } from "@/lib/a11y/roving";
import { Diagnostic, SimpleBlock, SimpleSetting, studioApi } from "@/lib/documents/api";
import { brandVariant } from "@/lib/documents/appearance";
import { AppearanceOverrides, BrandOverrides, insertNode, moveNode, moveWithinParent, removeNode, Spacing, TemplateContent, TemplateNode, TextContent, updateNode, withFreshIds } from "@/lib/documents/layout";
import { conditionPreset, getPath, matchSimpleBlock, plainText, setPath, setToggle, setVariant, sizeChoice, sizeFor, textContent, toggleValue, variantValue } from "@/lib/documents/simple";

type Tab = "design" | "content" | "page";
type Props = { brandId: string | null; onDiagnostics: (items: Diagnostic[]) => void; onOpenAdvanced: () => void };

const TABS: { id: Tab; icon: StudioIconName }[] = [
  { id: "design", icon: "design" },
  { id: "content", icon: "sections" },
  { id: "page", icon: "document" },
];
// Schriften im Einfach-Modus: serifenlos oder mit Serifen (Überschrift und Text gleich)
const FONT_CHOICES = { sans: "liberation_sans", serif: "liberation_serif" } as const;
// Ränder in mm (oben, rechts, unten, links); «Normal» = Standard von PageSetup (layout.py)
const MARGINS = {
  narrow: { top: 15, right: 15, bottom: 15, left: 15 },
  normal: { top: 22, right: 20, bottom: 22, left: 20 },
  wide: { top: 30, right: 25, bottom: 30, left: 25 },
} as const;
type MarginChoice = keyof typeof MARGINS;

export function SimpleDesigner({ brandId, onDiagnostics, onOpenAdvanced }: Props) {
  const t = useTranslations("documentStudio");
  const { content, setContent, protocolStructure } = useDesigner();
  const [tab, setTab] = useState<Tab>("design");
  // Ausgewählter Knoten (oberste Ebene) und ggf. Baustein des Protokollinhalts («source:…»)
  const [selected, setSelected] = useState<string | null>(null);
  const [selectedSource, setSelectedSource] = useState<string | null>(null);
  // Kontextleiste am Element (D2): Ziel des letzten Klicks in die Vorschau
  const [bar, setBar] = useState<string | null>(null);
  const panelRef = useRef<HTMLElement | null>(null);
  const previewRef = useRef<HTMLElement | null>(null);
  const names = useBlockNames();
  const baseId = useId();
  const tabId = (id: Tab) => `${baseId}-tab-${id}`;
  const panelId = `${baseId}-panel`;

  const titlePageIds = useMemo(() => new Set(content.title_page.children.map((node) => node.id)), [content.title_page.children]);
  const protocolNode = content.body.find(isProtocolContent) ?? null;

  function sourceTitle(key: string): string | null {
    for (const element of protocolStructure?.elements ?? []) {
      const block = element.blocks.find((item) => item.key === key);
      if (block) return block.title || element.title;
    }
    return null;
  }

  function labelFor(nodeId: string): string | null {
    if (nodeId.startsWith(MASTER_PREFIX)) return t(`contextBar.master.${nodeId.slice(MASTER_PREFIX.length)}`);
    if (nodeId.startsWith(SOURCE_PREFIX)) return sourceTitle(nodeId.slice(SOURCE_PREFIX.length)) ?? (protocolNode ? names.label(protocolNode) : null);
    if (titlePageIds.has(nodeId)) return t("simple.titlePage");
    const node = content.body.find((item) => item.id === nodeId);
    return node ? names.label(node) : null;
  }

  // Zeile im Reiter «Inhalt» zeigen; «focus» legt den Fokus auf ihren Namen bzw. Schalter
  function reveal(nodeId: string, focus?: string) {
    window.setTimeout(() => {
      const row = panelRef.current?.querySelector<HTMLElement>(`[data-simple-node="${CSS.escape(nodeId)}"]`);
      row?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
      if (focus) row?.querySelector<HTMLElement>(focus)?.focus();
    }, 0);
  }

  /** Klick in die Vorschau: Element wählen und die Kontextleiste daran öffnen. */
  function pick(nodeId: string) {
    setBar(nodeId);
    setSelected(nodeId.startsWith(SOURCE_PREFIX) ? (protocolNode?.id ?? null) : nodeId);
    setSelectedSource(nodeId.startsWith(SOURCE_PREFIX) ? nodeId.slice(SOURCE_PREFIX.length) : null);
  }

  /** Escape in der Leiste: schliessen, Fokus zurück auf das Element in der Vorschau. */
  function closeBar() {
    const target = bar;
    setBar(null);
    if (target) window.setTimeout(() => previewRef.current?.querySelector<HTMLElement>(`[data-hit="${CSS.escape(target)}"]`)?.focus(), 0);
  }

  /** «Mehr»: alle Einstellungen im Reiter «Inhalt» bzw. «Seite» (Titelseite, Kopf-/Fusszeile). */
  function more(nodeId: string, focus = ".studio-simple-block-name") {
    setBar(null);
    if (titlePageIds.has(nodeId) || nodeId.startsWith(MASTER_PREFIX)) {
      setTab("page");
      window.setTimeout(() => document.getElementById(tabId("page"))?.focus(), 0);
      return;
    }
    setTab("content");
    if (nodeId.startsWith(SOURCE_PREFIX)) {
      if (!protocolNode) return;
      setSelected(protocolNode.id);
      setSelectedSource(nodeId.slice(SOURCE_PREFIX.length));
      reveal(protocolNode.id, focus);
      return;
    }
    setSelected(nodeId);
    setSelectedSource(null);
    reveal(nodeId, focus);
  }

  /** Ausblenden aus der Leiste: Abschnitt aus, danach im Reiter «Inhalt» am Schalter (wieder einblenden). */
  function hide(nodeId: string) {
    setContent(updateNode(content, nodeId, { enabled: false }));
    announce(t("contextBar.hidden", { name: labelFor(nodeId) ?? "" }));
    more(nodeId, ".studio-simple-switch");
  }

  const barLabel = bar ? labelFor(bar) : null;

  return (
    <div className="studio-simple">
      <aside ref={panelRef} className="studio-simple-panel" aria-label={t("simple.title")}>
        <div className="studio-rail">
          <div
            className="studio-rail-tabs"
            role="tablist"
            aria-orientation="vertical"
            aria-label={t("simple.title")}
            onKeyDown={(event) => rovingKeyDown(event, { itemSelector: '[role="tab"]', orientation: "vertical", onMove: (element) => element.dataset.tabId && setTab(element.dataset.tabId as Tab) })}
          >
            {TABS.map((item) => (
              <button
                key={item.id}
                id={tabId(item.id)}
                type="button"
                role="tab"
                data-tab-id={item.id}
                className={item.id === tab ? "studio-rail-item studio-rail-item-active" : "studio-rail-item"}
                aria-selected={item.id === tab}
                aria-controls={item.id === tab ? panelId : undefined}
                tabIndex={item.id === tab ? 0 : -1}
                onClick={() => setTab(item.id)}
              >
                <StudioIcon name={item.icon} />
                <span>{t(`simple.tab.${item.id}`)}</span>
              </button>
            ))}
          </div>
        </div>
        <div className="studio-simple-body" role="tabpanel" id={panelId} aria-labelledby={tabId(tab)}>
          <h2 className="studio-section-title">{t(`simple.tab.${tab}`)}</h2>
          {tab === "design" ? <LookStep brandId={brandId} /> : null}
          {tab === "content" ? (
            <ContentStep
              selected={selected}
              selectedSource={selectedSource}
              onSelect={(id) => {
                setBar(null);
                setSelected((current) => (current === id ? null : id));
                setSelectedSource(null);
              }}
              onOpenAdvanced={onOpenAdvanced}
            />
          ) : null}
          {tab === "page" ? <PageStep /> : null}
          <div className="studio-simple-note">
            <span>{t("simple.openAdvancedHelp")}</span>
            <button type="button" className="button-secondary" onClick={onOpenAdvanced}>
              {t("simple.openAdvanced")}
            </button>
          </div>
        </div>
      </aside>
      <main ref={previewRef} className="studio-simple-preview" aria-label={t("designer.workspace")}>
        <PreviewPanel
          brandId={brandId}
          onDiagnostics={onDiagnostics}
          picking={{
            selected: bar ?? (selectedSource ? `${SOURCE_PREFIX}${selectedSource}` : selected),
            onPick: pick,
            labelFor,
            bar: bar && barLabel ? <ContextBar target={bar} label={barLabel} onClose={closeBar} onMore={() => more(bar)} onHide={content.body.some((node) => node.id === bar) ? () => hide(bar) : null} /> : null,
          }}
        />
      </main>
    </div>
  );
}

// ── Namen ───────────────────────────────────────────────────────────────────

function useBlockNames() {
  const t = useTranslations("documentStudio");
  const { catalog } = useDesigner();
  return useMemo(
    () => ({
      block: (node: TemplateNode) => matchSimpleBlock(catalog.simple, node),
      label: (node: TemplateNode) => {
        const block = matchSimpleBlock(catalog.simple, node);
        if (node.name) return node.name;
        // Abschnitte und Kästen mit Titel heissen wie ihr Titel
        const title = plainText(node.title as TextContent | undefined);
        if (title) return title;
        if (block && block.key !== "group" && block.key !== "data") return t(`simple.block.${block.key}.name`);
        if (node.type === "data_block") return t(`component.${String(node.component)}`);
        return t(`nodeType.${node.type}`);
      },
    }),
    [catalog.simple, t]
  );
}

// ── Reiter «Design» ─────────────────────────────────────────────────────────

function useOverrides() {
  const { content, setContent } = useDesigner();
  const overrides: BrandOverrides = content.settings.brand_overrides ?? {};
  const set = (patch: Partial<BrandOverrides>, key: string) =>
    setContent({ ...content, settings: { ...content.settings, brand_overrides: { ...overrides, ...patch } } }, `simple:overrides:${key}`);
  return { overrides, set };
}

function LookStep({ brandId }: { brandId: string | null }) {
  const t = useTranslations("documentStudio");
  const { catalog, brand, brands, assets, setAssets, capabilities, editable } = useDesigner();
  const { overrides, set } = useOverrides();
  const [logoPicker, setLogoPicker] = useState(false);
  const brandName = (brands.find((item) => item.id === brandId) ?? brands.find((item) => item.is_default))?.name ?? "";
  const brandPrimary = brand.tokens.colors.primary;
  const primary = overrides.primary ?? brandPrimary;
  // Farbkreise: Farben des Erscheinungsbilds, ohne Doppelte
  const swatches = [brandPrimary, brand.tokens.colors.secondary, brand.tokens.colors.accent, brand.tokens.colors.heading]
    .map((value) => normalizeHex(value))
    .filter((value, index, all): value is string => value !== null && all.indexOf(value) === index);
  const setPrimary = (value: string | null) => set({ primary: value, heading: value }, "primary");
  const customColor = !swatches.includes(normalizeHex(primary) ?? "");
  const fontChoice = overrides.body_font === FONT_CHOICES.serif ? "serif" : overrides.body_font === FONT_CHOICES.sans ? "sans" : "";
  const logo = overrides.logo_asset_id ? assets.find((asset) => asset.id === overrides.logo_asset_id) : null;
  const profileLogo = assets.find((asset) => asset.id === brand.tokens.assets.logo) ?? null;
  // Farbvorschläge aus dem Logo dieses Dokuments bzw. des Profils, sonst dem der Organisation
  const logoUrl = (logo ?? profileLogo)?.content_url ?? undefined;
  const shownLogo = logo ?? (overrides.logo_asset_id ? null : profileLogo);

  return (
    <div className="studio-simple-fields">
      <div className="field-stack">
        <span className="field-label">{t("simple.look.style")}</span>
        <div className="studio-variant-list studio-simple-styles" role="radiogroup" aria-label={t("simple.look.style")}>
          <button type="button" role="radio" aria-checked={!overrides.appearance_base} className={!overrides.appearance_base ? "studio-variant studio-variant-active" : "studio-variant"} disabled={!editable} title={t("simple.look.fromBrandHelp")} onClick={() => set({ appearance_base: null }, "style")}>
            <span className="studio-simple-style-brand" aria-hidden="true">
              <StudioIcon name="design" size={22} />
            </span>
            <span className="studio-variant-name">{t("simple.look.fromBrand")}</span>
          </button>
          {catalog.simple.styles.map((key) => (
            <button key={key} type="button" role="radio" aria-checked={overrides.appearance_base === key} className={overrides.appearance_base === key ? "studio-variant studio-variant-active" : "studio-variant"} disabled={!editable} title={t(`appearance.base.${key}.help`)} onClick={() => set({ appearance_base: key }, "style")}>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img className="studio-variant-thumb studio-simple-style-thumb" src={studioApi.exampleThumbnailUrl(key)} alt="" loading="lazy" />
              <span className="studio-variant-name">{t(`appearance.base.${key}.name`)}</span>
            </button>
          ))}
        </div>
        <span className="field-help">{overrides.appearance_base ? t(`appearance.base.${overrides.appearance_base}.help`) : t("simple.look.styleHelp")}</span>
      </div>

      <div className="field-stack">
        <span className="field-label">{t("simple.look.color")}</span>
        <div className="studio-simple-swatches" role="radiogroup" aria-label={t("simple.look.color")}>
          {swatches.map((value) => {
            const active = normalizeHex(primary) === value;
            const isBrand = value === normalizeHex(brandPrimary);
            return (
              <button
                key={value}
                type="button"
                role="radio"
                aria-checked={active}
                className={active ? "studio-simple-swatch studio-simple-swatch-active" : "studio-simple-swatch"}
                // Laufzeitfarbe aus dem Erscheinungsbild
                style={{ background: value }}
                aria-label={isBrand ? t("simple.look.colorBrand") : value}
                title={isBrand ? t("simple.look.colorBrand") : value}
                disabled={!editable}
                onClick={() => setPrimary(isBrand ? null : value)}
              >
                {active ? <StudioIcon name="check" size={16} /> : null}
              </button>
            );
          })}
          <ColorInput
            aria-label={t("simple.look.colorCustom")}
            className={customColor ? "studio-simple-swatch studio-simple-swatch-active" : "studio-simple-swatch studio-simple-swatch-add"}
            icon={customColor ? undefined : <StudioIcon name="plus" size={16} />}
            value={primary}
            disabled={!editable}
            swatches={swatches.map((value) => ({ value, label: value }))}
            suggestionsFromImage={logoUrl}
            contrastHint
            onChange={(value) => setPrimary(value)}
          />
        </div>
        <span className="field-help">{brandName ? t("simple.look.colorFromBrand", { name: brandName }) : t("simple.look.colorBrand")}</span>
      </div>

      <div className="field-stack">
        <span className="field-label">{t("simple.look.font")}</span>
        <div className="studio-variant-list studio-simple-fonts" role="radiogroup" aria-label={t("simple.look.font")}>
          {(["", "sans", "serif"] as const).map((choice) => (
            <button
              key={choice || "brand"}
              type="button"
              role="radio"
              aria-checked={fontChoice === choice}
              className={fontChoice === choice ? "studio-variant studio-variant-active" : "studio-variant"}
              disabled={!editable}
              onClick={() => {
                const font = choice ? FONT_CHOICES[choice] : null;
                set({ body_font: font, heading_font: font }, "font");
              }}
            >
              <span className={choice === "serif" ? "studio-simple-font-sample studio-simple-font-serif" : "studio-simple-font-sample"} aria-hidden="true">
                Aa
              </span>
              <span className="studio-variant-name">{choice === "serif" ? t("simple.look.fontSerif") : choice === "sans" ? t("simple.look.fontSans") : t("simple.look.fontBrand")}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="field-stack">
        <span className="field-label">{t("document.logo")}</span>
        <div className="studio-simple-logo">
          <span className="studio-simple-logo-thumb" aria-hidden="true">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            {shownLogo?.content_url ? <img src={shownLogo.content_url} alt="" /> : <StudioIcon name="image" size={18} />}
          </span>
          <span className="studio-simple-logo-name">{logo ? logo.name : overrides.logo_asset_id ? t("props.imageMissing") : t("document.logoFromBrand")}</span>
          <button type="button" className="button-ghost" disabled={!editable} onClick={() => setLogoPicker(true)}>
            {t("simple.look.logoReplace")}
          </button>
          {overrides.logo_asset_id && (
            <button type="button" className="button-ghost" disabled={!editable} onClick={() => set({ logo_asset_id: null }, "logo")}>
              {t("document.reset")}
            </button>
          )}
        </div>
        <AssetPicker open={logoPicker} onClose={() => setLogoPicker(false)} assets={assets} onAssetsChange={setAssets} canUpload={capabilities.manage_brand} defaultCategory="logo" onPick={(asset) => set({ logo_asset_id: asset.id }, "logo")} />
      </div>
    </div>
  );
}

// ── Reiter «Inhalt» ─────────────────────────────────────────────────────────

/** Was gerade gezogen wird: ein Abschnitt oder eine Baustein-Kachel. */
type Dragged = { kind: "node"; id: string } | { kind: "add"; key: string };

function ContentStep({ selected, selectedSource, onSelect, onOpenAdvanced }: { selected: string | null; selectedSource: string | null; onSelect: (id: string) => void; onOpenAdvanced: () => void }) {
  const t = useTranslations("documentStudio");
  const tKeyboard = useTranslations("common.keyboard");
  const { content, setContent, catalog, editable } = useDesigner();
  const names = useBlockNames();
  const confirm = useConfirm();
  const [dragged, setDragged] = useState<Dragged | null>(null);
  // Einfügeposition beim Ziehen (vor diesem Index; body.length = am Ende)
  const [dropAt, setDropAt] = useState<number | null>(null);
  const body = content.body;

  function add(key: string, index?: number) {
    const entry = catalog.library.find((item) => item.key === key);
    if (!entry) return;
    const node = withFreshIds(entry.node);
    const after = selected ? body.findIndex((item) => item.id === selected) : -1;
    setContent(insertNode(content, "body", null, index ?? (after >= 0 ? after + 1 : body.length), node));
    onSelect(node.id);
  }

  function move(from: number, to: number) {
    const node = body[from];
    if (!node || to < 0 || to >= body.length) return;
    setContent(moveWithinParent(content, node.id, to > from ? 1 : -1));
  }

  function finishDrag() {
    setDragged(null);
    setDropAt(null);
  }

  function drop(index: number) {
    const current = dragged;
    finishDrag();
    if (!current) return;
    if (current.kind === "add") {
      add(current.key, index);
      return;
    }
    const from = body.findIndex((item) => item.id === current.id);
    if (from < 0 || index === from || index === from + 1) return;
    setContent(moveNode(content, current.id, "body", null, index));
    const to = index > from ? index - 1 : index;
    announce(tKeyboard("moved", { name: names.label(body[from]), position: to + 1, total: body.length }));
  }

  // Ziehen über einer Zeile: obere Hälfte = davor, untere = danach
  function overRow(event: DragEvent<HTMLElement>, index: number) {
    if (!dragged) return;
    event.preventDefault();
    const rect = event.currentTarget.getBoundingClientRect();
    const at = event.clientY > rect.top + rect.height / 2 ? index + 1 : index;
    if (at !== dropAt) setDropAt(at);
  }

  async function remove(node: TemplateNode) {
    if (!(await confirm({ message: t("simple.removeConfirm", { name: names.label(node) }), tone: "danger", confirmLabel: t("simple.remove") }))) return;
    setContent(removeNode(content, node.id));
  }

  const addEntries = catalog.simple.add.map((key) => catalog.library.find((item) => item.key === key)).filter((entry): entry is NonNullable<typeof entry> => !!entry);

  return (
    <div className="studio-simple-fields">
      <div className="field-stack">
        <span className="field-label">
          {t("simple.sections")} <span className="studio-simple-label-note">{editable ? t("simple.sectionsDragHint") : null}</span>
        </span>
        <p className="field-help">{t("simple.contentHelp")}</p>
        <ol className="studio-simple-blocks">
          {body.map((node, index) => {
            const block = names.block(node);
            const isOpen = selected === node.id;
            const on = node.enabled !== false;
            const label = names.label(node);
            const classes = ["studio-simple-block", isOpen ? "studio-simple-block-open" : "", on ? "" : "studio-simple-block-off", dragged?.kind === "node" && dragged.id === node.id ? "studio-simple-block-dragging" : "", dropAt === index ? "studio-simple-block-drop" : "", dropAt === index + 1 && index === body.length - 1 ? "studio-simple-block-drop-after" : ""];
            return (
              <li key={node.id} data-simple-node={node.id} className={classes.filter(Boolean).join(" ")} onDragOver={(event) => overRow(event, index)} onDrop={(event) => {
                event.preventDefault();
                if (dropAt !== null) drop(dropAt);
              }}>
                <div
                  className="studio-simple-block-row"
                  draggable={editable}
                  onDragStart={(event) => {
                    event.dataTransfer.effectAllowed = "move";
                    event.dataTransfer.setData("text/plain", node.id);
                    setDragged({ kind: "node", id: node.id });
                  }}
                  onDragEnd={finishDrag}
                >
                  {editable ? (
                    <span className="studio-simple-grip" aria-hidden="true">
                      <StudioIcon name="grip" size={16} />
                    </span>
                  ) : null}
                  <span className="studio-simple-block-icon" aria-hidden="true">
                    <StudioIcon name={nodeTypeIcon(node.type, node.role as string | undefined)} size={16} />
                  </span>
                  <button
                    type="button"
                    className="studio-simple-block-name"
                    aria-expanded={isOpen}
                    data-reorder-key={`simple:${node.id}`}
                    aria-keyshortcuts={editable ? "Alt+ArrowUp Alt+ArrowDown" : undefined}
                    onClick={() => onSelect(node.id)}
                    onKeyDown={
                      editable
                        ? (event) =>
                            reorderKeyDown(event, {
                              index,
                              count: body.length,
                              focusKey: `simple:${node.id}`,
                              move: (from, to) => {
                                move(from, to);
                                announce(tKeyboard("moved", { name: label, position: to + 1, total: body.length }));
                              },
                            })
                        : undefined
                    }
                  >
                    <span className="studio-simple-block-title">{label}</span>
                    <span className="studio-simple-block-desc">{on ? <BlockSummary node={node} block={block} /> : t("simple.hidden")}</span>
                  </button>
                  {editable && body.length > 1 ? (
                    <span className="studio-simple-reorder">
                      <ReorderButtons itemKey={`simple:${node.id}`} name={label} index={index} count={body.length} onMove={move} />
                    </span>
                  ) : null}
                  <button
                    type="button"
                    role="switch"
                    aria-checked={on}
                    aria-label={t("simple.visible", { name: label })}
                    className={on ? "studio-simple-switch studio-simple-switch-on" : "studio-simple-switch"}
                    disabled={!editable}
                    onClick={() => setContent(updateNode(content, node.id, { enabled: !on }))}
                  >
                    <span className="studio-simple-switch-knob" />
                  </button>
                </div>
                {isOpen ? (
                  <div className="studio-simple-block-settings">
                    {block ? (
                      block.settings.map((setting) => <SettingField key={setting.key} node={node} block={block} setting={setting} />)
                    ) : (
                      <p className="field-help">{t("simple.custom")}</p>
                    )}
                    {block?.key === "group" || !block ? (
                      <button type="button" className="button-secondary" onClick={onOpenAdvanced}>
                        {t("simple.openAdvanced")}
                      </button>
                    ) : null}
                    {isProtocolContent(node) && selectedSource ? <SourceAppearance node={node} sourceKey={selectedSource} /> : null}
                    {editable && !node.locked ? (
                      <button type="button" className="button-ghost studio-simple-remove" onClick={() => void remove(node)}>
                        {t("simple.remove")}
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </li>
            );
          })}
        </ol>
        {dragged ? (
          <p
            className={dropAt === body.length ? "studio-simple-drop studio-simple-drop-active" : "studio-simple-drop"}
            onDragOver={(event) => {
              event.preventDefault();
              if (dropAt !== body.length) setDropAt(body.length);
            }}
            onDrop={(event) => {
              event.preventDefault();
              drop(body.length);
            }}
          >
            {t("simple.dropHere")}
          </p>
        ) : null}
      </div>
      {editable && addEntries.length > 0 ? (
        <div className="field-stack">
          <span className="field-label">{t("simple.add")}</span>
          <div className="studio-tile-grid studio-simple-tiles">
            {addEntries.map((entry) => {
              const name = t(`library.entry.${entry.key}`);
              return (
                <button
                  key={entry.key}
                  type="button"
                  className="studio-tile"
                  draggable
                  title={t(`library.help.${entry.key}`)}
                  aria-label={t("palette.insert", { name })}
                  aria-description={t(`library.help.${entry.key}`)}
                  onDragStart={(event) => {
                    event.dataTransfer.effectAllowed = "copy";
                    event.dataTransfer.setData("text/plain", entry.key);
                    setDragged({ kind: "add", key: entry.key });
                  }}
                  onDragEnd={finishDrag}
                  onClick={() => add(entry.key)}
                >
                  <StudioIcon name={nodeTypeIcon(entry.node.type, entry.node.role as string | undefined)} size={20} />
                  <span className="studio-tile-name">{name}</span>
                </button>
              );
            })}
          </div>
          <span className="field-help">{t("simple.addHelp")}</span>
        </div>
      ) : null}
    </div>
  );
}

function BlockSummary({ node, block }: { node: TemplateNode; block: SimpleBlock | null }) {
  const t = useTranslations("documentStudio");
  const { catalog } = useDesigner();
  if (!block) return <>{t("simple.customShort")}</>;
  const text = block.settings.find((setting): setting is Extract<SimpleSetting, { kind: "text" | "markdown" }> => setting.kind === "text" || setting.kind === "markdown");
  if (text) {
    const value = text.kind === "markdown" ? String(getPath(node, text.path) ?? "") : plainText(getPath(node, text.path) as never);
    if (value) return <>{value.length > 60 ? `${value.slice(0, 60)}…` : value}</>;
  }
  const preset = conditionPreset(catalog.simple, node);
  if (preset && preset !== "custom") return <>{t(`simple.condition.${preset}`)}</>;
  return <>{t(`simple.block.${block.key}.help`)}</>;
}

function SettingField({ node, block, setting }: { node: TemplateNode; block: SimpleBlock; setting: SimpleSetting }) {
  const t = useTranslations("documentStudio");
  const { content, setContent, catalog, brand, assets, setAssets, capabilities, editable } = useDesigner();
  const [picker, setPicker] = useState(false);
  const label = (suffix = "label") => t(`simple.setting.${block.key}.${setting.key}.${suffix}`);
  const replace = (next: TemplateNode, mergeKey?: string) => setContent(updateNode(content, node.id, () => next), mergeKey ? `simple:${node.id}:${mergeKey}` : undefined);

  switch (setting.kind) {
    case "toggle":
      return (
        <label className="studio-simple-check">
          <input type="checkbox" checked={toggleValue(node, setting)} disabled={!editable} onChange={(event) => replace(setToggle(node, setting, event.target.checked))} />
          <span>
            {label()}
            <span className="field-help">{label("help")}</span>
          </span>
        </label>
      );
    case "variant": {
      const inherited = brandVariant(brand.tokens, catalog.appearance, setting.appearance);
      return (
        <label className="field-stack">
          <span className="field-label">{label()}</span>
          <Select value={variantValue(node, setting.appearance)} disabled={!editable} onChange={(event) => replace(setVariant(node, setting.appearance, event.target.value))}>
            <option value="">{t("simple.variantInherit", { value: t(`appearance.variant.${setting.appearance}.${inherited}`) })}</option>
            {setting.options.map((option) => (
              <option key={option} value={option}>
                {t(`appearance.variant.${setting.appearance}.${option}`)}
              </option>
            ))}
          </Select>
        </label>
      );
    }
    case "text": {
      const value = plainText(getPath(node, setting.path) as never);
      if (value === null) return <p className="field-help">{t("simple.textWithFields")}</p>;
      const multiline = node.type === "text" && (node.role ?? "paragraph") === "paragraph";
      return (
        <label className="field-stack">
          <span className="field-label">{label()}</span>
          {multiline ? (
            <textarea rows={3} value={value} disabled={!editable} onChange={(event) => replace(setPath(node, setting.path, textContent(event.target.value)), setting.key)} />
          ) : (
            <input value={value} disabled={!editable} onChange={(event) => replace(setPath(node, setting.path, textContent(event.target.value)), setting.key)} />
          )}
        </label>
      );
    }
    case "markdown":
      return (
        <label className="field-stack">
          <span className="field-label">{label()}</span>
          <textarea rows={5} value={String(getPath(node, setting.path) ?? "")} disabled={!editable} onChange={(event) => replace(setPath(node, setting.path, event.target.value), setting.key)} />
          <span className="field-help">{label("help")}</span>
        </label>
      );
    case "names": {
      const fields = (getPath(node, setting.path) as { label?: string | null; name?: string | null }[] | undefined) ?? [{}, {}];
      const write = (next: typeof fields) => replace(setPath(node, setting.path, next), setting.key);
      return (
        <div className="field-stack">
          <span className="field-label">{label()}</span>
          {fields.map((field, index) => (
            <div key={index} className="studio-simple-name-row">
              <input value={field.label ?? ""} placeholder={label("placeholder")} aria-label={t("simple.signatureLabel", { number: index + 1 })} disabled={!editable} onChange={(event) => write(fields.map((item, itemIndex) => (itemIndex === index ? { ...item, label: event.target.value || null } : item)))} />
              <button type="button" className="button-icon-soft button-icon-soft-sm" aria-label={t("simple.signatureRemove", { number: index + 1 })} disabled={!editable || fields.length <= 1} onClick={() => write(fields.filter((_, itemIndex) => itemIndex !== index))}>
                ✕
              </button>
            </div>
          ))}
          <button type="button" className="button-ghost studio-simple-inline-add" disabled={!editable || fields.length >= 12} onClick={() => write([...fields, { label: null, name: null }])}>
            {t("simple.signatureAdd")}
          </button>
        </div>
      );
    }
    case "multi": {
      const current = (getPath(node, setting.path) as string[] | undefined) ?? setting.default;
      return (
        <fieldset className="studio-simple-multi">
          <legend className="field-label">{label()}</legend>
          {setting.options.map((option) => (
            <label key={option} className="studio-simple-check">
              <input
                type="checkbox"
                checked={current.includes(option)}
                disabled={!editable}
                onChange={(event) => replace(setPath(node, setting.path, event.target.checked ? setting.options.filter((item) => item === option || current.includes(item)) : current.filter((item) => item !== option)))}
              />
              <span>{block.key === "metadata" ? t(`metadataField.${option}`) : label(`option.${option}`)}</span>
            </label>
          ))}
        </fieldset>
      );
    }
    case "image": {
      const source = getPath(node, setting.path) as { kind?: string; asset_id?: string | null; path?: string } | undefined;
      const asset = source?.kind === "asset" ? assets.find((item) => item.id === source.asset_id) : null;
      return (
        <div className="field-stack">
          <span className="field-label">{label()}</span>
          <button type="button" className="button-secondary" disabled={!editable} onClick={() => setPicker(true)}>
            {asset ? asset.name : source?.kind === "binding" ? t(`binding.${String(source.path ?? "").replace(/\./g, "_")}`) : t("simple.imageChoose")}
          </button>
          <AssetPicker open={picker} onClose={() => setPicker(false)} assets={assets} onAssetsChange={setAssets} canUpload={capabilities.manage_brand} defaultCategory="image" onPick={(picked) => replace(setPath(node, setting.path, { kind: "asset", asset_id: picked.id }))} />
        </div>
      );
    }
    case "align":
    case "size": {
      // Textstil (Kontextleiste D2): dieselben Stufen wie in der Leiste
      const base = setting.kind === "size" ? Number((brand.tokens.typography as Record<string, unknown>)[setting.base]) || 12 : 0;
      const value = setting.kind === "size" ? sizeChoice(node, setting, base) : String(getPath(node, setting.path) ?? "left");
      const options = setting.kind === "size" ? Object.keys(setting.options) : setting.options;
      return (
        <div className="field-stack">
          <span className="field-label">{label()}</span>
          <SegmentedControl<string>
            aria-label={label()}
            value={value}
            onChange={(option) =>
              replace(setting.kind === "size" ? setPath(node, setting.path, sizeFor(base, setting.options[option])) : setPath(node, setting.path, option === "left" ? null : option))
            }
            options={options.map((option) => ({ value: option, label: t(`contextBar.${setting.kind}.${option}`), disabled: !editable }))}
          />
        </div>
      );
    }
    case "color": {
      const current = getPath(node, setting.path) as string | null | undefined;
      return (
        <div className="field-stack">
          <span className="field-label">{label()}</span>
          <span className="u-flex u-gap-2">
            <ColorInput aria-label={label()} value={current ?? brand.colors.heading} disabled={!editable} suggestionsFromImage={null} onChange={(value) => replace(setPath(node, setting.path, value), setting.key)} />
            {current ? (
              <button type="button" className="button-ghost" disabled={!editable} onClick={() => replace(setPath(node, setting.path, null))}>
                {t("document.reset")}
              </button>
            ) : null}
          </span>
        </div>
      );
    }
    case "condition": {
      const preset = conditionPreset(catalog.simple, node);
      if (preset === "custom") return <p className="field-help">{t("simple.conditionCustom")}</p>;
      if (!preset) return null;
      return (
        <label className="studio-simple-check">
          <input type="checkbox" checked={!!node.visible_if} disabled={!editable} onChange={(event) => replace({ ...node, visible_if: event.target.checked ? catalog.simple.conditions[preset] : null })} />
          <span>{t(`simple.condition.${preset}`)}</span>
        </label>
      );
    }
  }
}

/** Darstellung eines einzelnen Bausteins des Protokollinhalts (Klick in der Vorschau). */
function SourceAppearance({ node, sourceKey }: { node: TemplateNode; sourceKey: string }) {
  const t = useTranslations("documentStudio");
  const { content, setContent, catalog, brand, protocolStructure, editable } = useDesigner();
  const block = protocolStructure?.elements.flatMap((element) => element.blocks.map((item) => ({ ...item, element: element.title }))).find((item) => item.key === sourceKey);
  if (!block || !catalog.appearance || block.appearance_kinds.length === 0) return null;
  const overrides = (node.block_appearance as Record<string, AppearanceOverrides> | undefined) ?? {};
  const nodeAppearance = node.appearance as AppearanceOverrides | undefined;
  return (
    <div className="studio-simple-source">
      <span className="field-label">{t("simple.sourceTitle", { name: block.title || block.element })}</span>
      <AppearanceEditor
        catalog={catalog.appearance}
        kinds={block.appearance_kinds}
        value={overrides[sourceKey]}
        inherited={(kind) => nodeAppearance?.[kind]?.variant ?? brandVariant(brand.tokens, catalog.appearance, kind)}
        inheritLabel={(value) => t("blockAppearance.inherit", { value })}
        disabled={!editable}
        onChange={(value) => {
          const all = { ...overrides };
          if (Object.keys(value).length > 0) all[sourceKey] = value;
          else delete all[sourceKey];
          setContent(updateNode(content, node.id, { block_appearance: all }), `simple:${node.id}:source:${sourceKey}`);
        }}
      />
    </div>
  );
}

// ── Reiter «Seite» ──────────────────────────────────────────────────────────

/** Titelseite sichtbar: eingeschaltet und ohne Bedingung bzw. mit der Bedingung der
 * mitgelieferten Vorlagen («Titelseite laut Profil»), die das Profil erfüllt. Der Schalter
 * entfernt die Bedingung: danach gilt er für diese Vorlage allein. */
function titlePageVisible(content: TemplateContent, brandTitlePage: boolean): boolean {
  if (!content.title_page.enabled) return false;
  const condition = content.title_page.visible_if as { op?: string; path?: string } | null | undefined;
  if (!condition) return true;
  return condition.path === "brand.title_page" && brandTitlePage;
}

/** Gewählte Randstufe; eigene Werte (Modus «Erweitert») passen zu keiner. */
function marginChoice(margins: Spacing | undefined): MarginChoice | "" {
  if (!margins) return "";
  const found = (Object.keys(MARGINS) as MarginChoice[]).find((key) => (["top", "right", "bottom", "left"] as const).every((side) => margins[side] === MARGINS[key][side]));
  return found ?? "";
}

function PageStep() {
  const t = useTranslations("documentStudio");
  const { content, setContent, brand, editable } = useDesigner();
  const titlePageOn = titlePageVisible(content, brand.tokens.layout.title_page);
  const setTitlePage = (on: boolean) => setContent({ ...content, title_page: { ...content.title_page, enabled: on, visible_if: null } } as TemplateContent);
  const margins = marginChoice(content.page.margins);
  // Eigene Ränder einer Seitenvorlage gehen vor (main.typ): dann wirkt die Wahl hier nicht
  const masterMargins = content.masters.some((master) => master.margins);
  const marginHint = masterMargins ? "simple.page.marginsMaster" : margins ? null : "simple.page.marginsCustom";
  return (
    <div className="studio-simple-fields">
      <div className="field-stack">
        <span className="field-label">{t("simple.page.format")}</span>
        {/* Querreview 1.14 Fund 9: gemeinsamer Segment-Umschalter statt der entfernten .studio-segmented */}
        <SegmentedControl<"portrait" | "landscape">
          aria-label={t("simple.page.format")}
          value={content.page.orientation === "landscape" ? "landscape" : "portrait"}
          onChange={(orientation) => setContent({ ...content, page: { ...content.page, orientation } })}
          options={(["portrait", "landscape"] as const).map((orientation) => ({ value: orientation, label: t(`simple.page.${orientation}`), disabled: !editable }))}
        />
      </div>
      <SwitchRow label={t("simple.page.titlePage")} help={t("simple.page.titlePageHelp")} on={titlePageOn} disabled={!editable} onToggle={() => setTitlePage(!titlePageOn)} />
      <HeaderFooterSettings />
      <div className="field-stack">
        <span className="field-label">{t("simple.page.margins")}</span>
        <SegmentedControl<MarginChoice | "">
          aria-label={t("simple.page.margins")}
          value={margins}
          onChange={(choice) => choice && setContent({ ...content, page: { ...content.page, margins: { ...MARGINS[choice] } } }, "simple:margins")}
          options={(Object.keys(MARGINS) as MarginChoice[]).map((choice) => ({ value: choice, label: t(`simple.page.margin.${choice}`), disabled: !editable }))}
        />
        {marginHint ? <span className="field-help">{t(marginHint)}</span> : null}
      </div>
    </div>
  );
}
