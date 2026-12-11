"use client";

// Kontextleiste am Element (Designer direkt gestalten D2, 1.15): ein Klick in die Vorschau des
// Modus «Einfach» öffnet über dem Element eine schwebende Leiste mit dessen wichtigsten Einstellungen
// (backend/app/documents/simple.py: «bar» je Baustein, SIMPLE_MASTER für Logo, Kopf- und Fusszeile).
// Alles Weitere unter «Mehr» im Reiter «Inhalt» bzw. «Seite». Tastatur (docs/rules/keyboard.md):
// Werkzeugleiste mit einem Tab-Halt, Pfeile wandern, Escape schliesst, der Fokus kehrt zum Element zurück.

import { ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { AssetPicker } from "@/components/documents/asset-picker";
import { isProtocolContent } from "@/components/documents/designer/block-appearance-panel";
import { useDesigner } from "@/components/documents/designer/designer-context";
import { StudioIcon, StudioIconName } from "@/components/documents/designer/studio-icons";
import { ColorInput, normalizeHex } from "@/components/ui/color-input";
import { Popover } from "@/components/ui/popover";
import { usePopupEscape } from "@/lib/hooks/use-popup-escape";
import { rovingKeyDown } from "@/lib/a11y/roving";
import type { SimpleSetting } from "@/lib/documents/api";
import { brandVariant, setAppearance } from "@/lib/documents/appearance";
import { AppearanceOverrides, BrandOverrides, TemplateNode, updateNode } from "@/lib/documents/layout";
import { getPath, matchSimpleBlock, setPath, setToggle, setVariant, sizeChoice, sizeFor, toggleValue, variantValue } from "@/lib/documents/simple";

export const SOURCE_PREFIX = "source:";
export const MASTER_PREFIX = "master:";

type Props = { target: string; label: string; onClose: () => void; onMore: () => void; onHide: (() => void) | null };

export function ContextBar({ target, label, onClose, onMore, onHide }: Props) {
  const t = useTranslations("documentStudio");
  const ref = useRef<HTMLDivElement>(null);
  usePopupEscape(true, onClose, ref);
  const items = () => Array.from(ref.current?.querySelectorAll<HTMLButtonElement>("button") ?? []).filter((item) => !item.disabled);
  // Ein Tab-Halt (roving tabindex): das aktive Element 0, alle anderen -1
  const rove = (current: HTMLElement | undefined) => items().forEach((item) => item.setAttribute("tabindex", item === current ? "0" : "-1"));
  useLayoutEffect(() => {
    const focused = items().find((item) => item === document.activeElement);
    rove(focused ?? items()[0]);
  });
  // Beim Öffnen (bzw. anderem Element) in die Leiste: per Tastatur gleich bedienbar
  useEffect(() => {
    items()[0]?.focus({ preventScroll: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target]);

  return (
    <div
      ref={ref}
      className="studio-ctx-bar"
      role="toolbar"
      aria-label={t("contextBar.toolbar", { name: label })}
      onKeyDown={(event) => rovingKeyDown(event, { itemSelector: "button", onMove: rove })}
      onFocus={(event) => (event.target instanceof HTMLButtonElement ? rove(event.target) : undefined)}
    >
      <span className="studio-ctx-label">{label}</span>
      <BarItems target={target} onHide={onHide} />
      <Sep />
      <BarButton icon="sliders" onClick={onMore} title={t("contextBar.moreHelp")}>
        {t("contextBar.more")}
      </BarButton>
    </div>
  );
}

function Sep() {
  return <span className="studio-ctx-sep" aria-hidden="true" />;
}

function BarButton({ icon, pressed, label, title, disabled, onClick, children }: { icon?: StudioIconName; pressed?: boolean; label?: string; title?: string; disabled?: boolean; onClick: () => void; children?: ReactNode }) {
  return (
    <button type="button" className={`${children ? "studio-ctx-item" : "studio-ctx-icon"}${pressed ? " studio-ctx-on" : ""}`} aria-pressed={pressed} aria-label={label} title={title ?? label} disabled={disabled} onClick={onClick}>
      {icon ? <StudioIcon name={icon} size={15} /> : null}
      {children}
    </button>
  );
}

function BarItems({ target, onHide }: { target: string; onHide: (() => void) | null }) {
  const t = useTranslations("documentStudio");
  const { content, setContent, catalog, brand, protocolStructure, editable } = useDesigner();
  if (target.startsWith(MASTER_PREFIX)) return <MasterItems element={target.slice(MASTER_PREFIX.length)} />;
  if (target.startsWith(SOURCE_PREFIX)) {
    // Baustein des Protokollinhalts: Darstellung seiner ersten Elementart mit Varianten
    const key = target.slice(SOURCE_PREFIX.length);
    const node = content.body.find(isProtocolContent);
    const block = protocolStructure?.elements.flatMap((element) => element.blocks).find((item) => item.key === key);
    const kind = block?.appearance_kinds.find((item) => (catalog.appearance?.variants[item]?.length ?? 0) > 1);
    if (!node || !kind) return null;
    const all = (node.block_appearance as Record<string, AppearanceOverrides> | undefined) ?? {};
    const inherited = (node.appearance as AppearanceOverrides | undefined)?.[kind]?.variant ?? brandVariant(brand.tokens, catalog.appearance, kind);
    const current = all[key]?.[kind]?.variant ?? inherited;
    const choose = (variant: string) => {
      const next = { ...all, [key]: setAppearance(all[key], kind, { variant: variant === inherited ? null : variant }) };
      if (!Object.keys(next[key]).length) delete next[key];
      setContent(updateNode(content, node.id, { block_appearance: next }));
    };
    return (
      <>
        <Sep />
        <Choices label={t("contextBar.style")} options={catalog.appearance.variants[kind]} current={current} text={(option) => t(`appearance.variant.${kind}.${option}`)} disabled={!editable} onChoose={choose} />
      </>
    );
  }
  const node = content.body.find((item) => item.id === target);
  const block = node ? matchSimpleBlock(catalog.simple, node) : null;
  if (!node || !block) return null;
  const settings = (block.bar ?? []).map((key) => block.settings.find((setting) => setting.key === key)).filter((setting): setting is SimpleSetting => !!setting);
  const write = (next: TemplateNode, mergeKey?: string) => setContent(updateNode(content, node.id, () => next), mergeKey ? `simple:${node.id}:${mergeKey}` : undefined);
  return (
    <>
      {settings.map((setting) => (
        <BarSetting key={setting.key} node={node} blockKey={block.key} setting={setting} write={write} />
      ))}
      {onHide && editable && !node.locked ? (
        <>
          <Sep />
          <BarButton icon="hidden" label={t("contextBar.hide")} onClick={onHide} />
        </>
      ) : null}
    </>
  );
}

function Choices({ label, options, current, text, icon, disabled, onChoose }: { label: string; options: string[]; current: string; text: (option: string) => string; icon?: (option: string) => StudioIconName; disabled: boolean; onChoose: (option: string) => void }) {
  return (
    <span className="studio-ctx-group" role="group" aria-label={label}>
      {options.map((option) => (
        <BarButton key={option} pressed={current === option} icon={icon?.(option)} label={icon ? text(option) : undefined} disabled={disabled} onClick={() => onChoose(option)}>
          {icon ? null : text(option)}
        </BarButton>
      ))}
    </span>
  );
}

function BarSetting({ node, blockKey, setting, write }: { node: TemplateNode; blockKey: string; setting: SimpleSetting; write: (next: TemplateNode, mergeKey?: string) => void }) {
  const t = useTranslations("documentStudio");
  const { catalog, brand, editable } = useDesigner();
  const [open, setOpen] = useState(false);
  const anchor = useRef<HTMLSpanElement>(null);
  const label = t(`simple.setting.${blockKey}.${setting.key}.label`);
  switch (setting.kind) {
    case "variant": {
      const inherited = brandVariant(brand.tokens, catalog.appearance, setting.appearance);
      const current = variantValue(node, setting.appearance) || inherited;
      return (
        <>
          <Sep />
          <Choices label={label} options={setting.options} current={current} text={(option) => t(`appearance.variant.${setting.appearance}.${option}`)} disabled={!editable} onChoose={(option) => write(setVariant(node, setting.appearance, option === inherited ? "" : option))} />
        </>
      );
    }
    case "align":
      return (
        <>
          <Sep />
          <Choices label={label} options={setting.options} current={String(getPath(node, setting.path) ?? "left")} text={(option) => t(`contextBar.align.${option}`)} icon={(option) => (option === "center" ? "alignCenter" : "alignLeft")} disabled={!editable} onChoose={(option) => write(setPath(node, setting.path, option === "left" ? null : option))} />
        </>
      );
    case "size": {
      const base = Number((brand.tokens.typography as Record<string, unknown>)[setting.base]) || 12;
      return (
        <>
          <Sep />
          <Choices label={label} options={Object.keys(setting.options)} current={sizeChoice(node, setting, base)} text={(option) => t(`contextBar.size.${option}`)} disabled={!editable} onChoose={(option) => write(setPath(node, setting.path, sizeFor(base, setting.options[option])))} />
        </>
      );
    }
    case "color": {
      const swatches = ["primary", "secondary", "accent", "heading", "text"].map((key) => normalizeHex(brand.colors[key])).filter((value, index, all): value is string => !!value && all.indexOf(value) === index);
      return (
        <>
          <Sep />
          <ColorInput
            className="studio-ctx-item studio-ctx-color"
            aria-label={label}
            value={String(getPath(node, setting.path) ?? brand.colors.heading ?? "")}
            disabled={!editable}
            swatches={swatches.map((value) => ({ value, label: value }))}
            suggestionsFromImage={null}
            icon={
              <span className="studio-ctx-color-face">
                <StudioIcon name="palette" size={14} />
                {t("contextBar.color")}
              </span>
            }
            onChange={(value) => write(setPath(node, setting.path, value), setting.key)}
          />
        </>
      );
    }
    case "toggle": {
      const on = toggleValue(node, setting);
      return (
        <BarButton pressed={on} disabled={!editable} onClick={() => write(setToggle(node, setting, !on))}>
          {t(`simple.setting.${blockKey}.${setting.key}.short`)}
        </BarButton>
      );
    }
    case "multi": {
      const current = (getPath(node, setting.path) as string[] | undefined) ?? setting.default;
      return (
        <>
          <Sep />
          <span ref={anchor} className="studio-ctx-group">
            <BarButton disabled={!editable} onClick={() => setOpen((value) => !value)}>
              {label}
            </BarButton>
          </span>
          <Popover open={open} onOpenChange={setOpen} anchorRef={anchor} role="dialog" label={label} className="studio-ctx-menu">
            {setting.options.map((option) => (
              <label key={option} className="studio-simple-check">
                <input
                  type="checkbox"
                  checked={current.includes(option)}
                  onChange={(event) => write(setPath(node, setting.path, event.target.checked ? setting.options.filter((item) => item === option || current.includes(item)) : current.filter((item) => item !== option)))}
                />
                <span>{t(`simple.setting.${blockKey}.${setting.key}.option.${option}`)}</span>
              </label>
            ))}
          </Popover>
        </>
      );
    }
    default:
      return null;
  }
}

/** Logo, Kopf- und Fusszeile: Übersteuerungen der Vorlage (settings.brand_overrides). */
function MasterItems({ element }: { element: string }) {
  const t = useTranslations("documentStudio");
  const { content, setContent, catalog, brand, assets, setAssets, capabilities, editable } = useDesigner();
  const [picker, setPicker] = useState(false);
  const overrides: BrandOverrides = content.settings.brand_overrides ?? {};
  const set = (patch: Partial<BrandOverrides>, key: string) => setContent({ ...content, settings: { ...content.settings, brand_overrides: { ...overrides, ...patch } } }, `simple:overrides:${key}`);
  const settings = catalog.simple.master.find((item) => item.key === element)?.settings ?? [];
  const profile = brand.tokens.layout.header_footer as Record<string, unknown>;
  return (
    <>
      {settings.map((setting) => {
        if (setting.kind === "logo")
          return (
            <span key={setting.key} className="studio-ctx-group">
              <Sep />
              <BarButton icon="swap" disabled={!editable} onClick={() => setPicker(true)}>
                {t("contextBar.logo.replace")}
              </BarButton>
              <BarButton pressed={!overrides.logo_asset_id} disabled={!editable || !overrides.logo_asset_id} onClick={() => set({ logo_asset_id: null }, "logo")}>
                {t("contextBar.logo.profile")}
              </BarButton>
              <AssetPicker open={picker} onClose={() => setPicker(false)} assets={assets} onAssetsChange={setAssets} canUpload={capabilities.manage_brand} defaultCategory="logo" onPick={(asset) => set({ logo_asset_id: asset.id }, "logo")} />
            </span>
          );
        const field = setting.field as keyof BrandOverrides;
        if (setting.kind === "override")
          return (
            <span key={setting.key} className="studio-ctx-group">
              <Sep />
              <Choices label={t(`contextBar.${element}.${setting.key}`)} options={setting.options} current={String(overrides[field] ?? profile[field] ?? setting.options[1])} text={(option) => t(`contextBar.size.${option}`)} disabled={!editable} onChoose={(option) => set({ [field]: option }, field)} />
            </span>
          );
        return (
          <span key={setting.key} className="studio-ctx-group">
            <Sep />
            <BarButton icon="remove" label={t(`contextBar.${element}.${setting.key}`)} disabled={!editable} onClick={() => set({ [field]: false }, field)} />
          </span>
        );
      })}
    </>
  );
}
