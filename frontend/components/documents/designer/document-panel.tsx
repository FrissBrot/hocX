"use client";

// Einstellungen des ganzen Dokuments (wenn kein Element ausgewählt ist): Seitenformat, Ränder,
// Spalten und Titelseite (Gruppe «Seite»), Seitenvorlagen (Kopf/Fuss, abweichende erste Seite), Nummerierung,
// Sprache, Brand-Profil und - für den Modus «Einfach» - Logo, Farben, Schriften sowie die
// Abschnitte zum Ein-/Ausschalten und Sortieren.

import { ReactNode, useEffect, useRef, useState } from "react";
import { BUILTIN_FONT_KEYS } from "@/lib/documents/builtin-fonts";
import { useTranslations } from "next-intl";

import { AssetPicker } from "@/components/documents/asset-picker";
import type { DocumentSection } from "@/components/documents/designer/right-panel";
import { modeAllows, useDesigner } from "@/components/documents/designer/designer-context";
import { HeaderFooterSettings } from "@/components/documents/designer/header-footer-settings";
import { AutoVerifyOptions } from "@/components/documents/designer/verify-options";
import { CheckField, ColorField, ConditionEditor, Field, NumberField, SpacingField } from "@/components/documents/designer/fields";
import { locales } from "@/i18n/locale-config.generated";
import { bindingLabel } from "@/components/documents/studio-labels";
import { BrandOverrides, inlineSummary, moveWithinParent, newNodeId, PageMaster, PageSetup, TemplateContent, TextContent, updateNode } from "@/lib/documents/layout";
import { Select } from "@/components/ui/select";
import { ColorInput } from "@/components/ui/color-input";

type Props = {
  brandId: string | null;
  brandMode: "follow" | "pinned";
  onBrandChange: (brandId: string | null) => void;
  onBrandModeChange: (mode: "follow" | "pinned") => void;
  // Profilwechsel erfordert bei veröffentlichten Vorlagen das Veröffentlichungsrecht
  brandLocked?: boolean;
  /** Sprung aus der eingeklappten rechten Schiene: Gruppe öffnen und zeigen (`at` macht jeden Sprung neu) */
  focusSection?: { section: DocumentSection; at: number } | null;
};

type SectionId = DocumentSection | "headerFooter" | "advanced";

const FONT_KEYS = BUILTIN_FONT_KEYS;

/** Akkordeon-Gruppe (Design: mehrere gleichzeitig offen, Zustand bleibt beim Auswählen erhalten). */
function Section({ id, title, children, open, onToggle }: { id: SectionId; title: string; children: ReactNode; open: boolean; onToggle: (id: SectionId, open: boolean) => void }) {
  return (
    <details className="studio-prop-group" open={open} data-section={id} onToggle={(event) => onToggle(id, event.currentTarget.open)}>
      <summary className="studio-prop-summary">{title}</summary>
      <div className="studio-prop-body">{children}</div>
    </details>
  );
}

export function DocumentPanel({ brandId, brandMode, onBrandChange, onBrandModeChange, brandLocked = false, focusSection = null }: Props) {
  const t = useTranslations("documentStudio");
  const tPdf = useTranslations("documentPdf");
  const { content, setContent, mode, brands, assets, setAssets, capabilities, editable, select } = useDesigner();
  const [logoPicker, setLogoPicker] = useState(false);
  const [openSections, setOpenSections] = useState<Set<SectionId>>(() => new Set<SectionId>(mode === "simple" ? ["sections", "design"] : ["page", "sections"]));
  const rootRef = useRef<HTMLDivElement>(null);
  const toggle = (id: SectionId, open: boolean) =>
    setOpenSections((current) => {
      if (current.has(id) === open) return current;
      const next = new Set(current);
      if (open) next.add(id);
      else next.delete(id);
      return next;
    });
  const sectionProps = (id: SectionId) => ({ id, open: openSections.has(id), onToggle: toggle });
  useEffect(() => {
    if (!focusSection) return;
    toggle(focusSection.section, true);
    const summary = rootRef.current?.querySelector<HTMLElement>(`[data-section="${focusSection.section}"] > summary`);
    summary?.scrollIntoView?.({ block: "start" });
    summary?.focus();
  }, [focusSection]);
  const page = content.page;
  const settings = content.settings;
  const overrides = settings.brand_overrides ?? {};
  const setPage = (patch: Partial<PageSetup>, key: string) => setContent({ ...content, page: { ...page, ...patch } }, `page:${key}`);
  const setSettings = (patch: Partial<TemplateContent["settings"]>, key: string) => setContent({ ...content, settings: { ...settings, ...patch } }, `settings:${key}`);
  const setOverrides = (patch: Partial<BrandOverrides>, key: string) => setSettings({ brand_overrides: { ...overrides, ...patch } }, `overrides:${key}`);
  const setMaster = (id: string, patch: Partial<PageMaster>) => setContent({ ...content, masters: content.masters.map((master) => (master.id === id ? { ...master, ...patch } : master)) });

  const sections = content.body;
  const label = (node: (typeof sections)[number]) =>
    node.name ||
    inlineSummary((node.title ?? node.content) as TextContent | undefined, (key) => (tPdf.has(key) ? tPdf(key) : key), (path) => bindingLabel(t, path)) ||
    (node.type === "data_block" ? t(`component.${node.component as string}`) : t(`nodeType.${node.type}`));

  return (
    <div className="studio-properties" aria-label={t("document.title")} ref={rootRef}>
      <fieldset className="studio-prop-fieldset" disabled={!editable}>
        <Section title={t("document.page")} {...sectionProps("page")}>
          <Field label={t("document.size")}>
            <Select value={page.size} onChange={(event) => setPage({ size: event.target.value as PageSetup["size"] }, "size")}>
              {["A4", "A5", "A3", "Letter", "Legal", ...(modeAllows(mode, "expert") ? ["custom"] : [])].map((size) => (
                <option key={size} value={size}>
                  {t(`document.sizeValue.${size}`)}
                </option>
              ))}
            </Select>
          </Field>
          {page.size === "custom" && (
            <div className="studio-field-grid">
              <NumberField label={t("document.width")} value={page.width} min={50} max={1200} suffix={t("brand.unitMm")} onChange={(width) => setPage({ width }, "width")} />
              <NumberField label={t("document.height")} value={page.height} min={50} max={1200} suffix={t("brand.unitMm")} onChange={(height) => setPage({ height }, "height")} />
            </div>
          )}
          <Field label={t("document.orientation")}>
            <Select value={page.orientation} onChange={(event) => setPage({ orientation: event.target.value as PageSetup["orientation"] }, "orientation")}>
              <option value="portrait">{t("document.portrait")}</option>
              <option value="landscape">{t("document.landscape")}</option>
            </Select>
          </Field>
          {modeAllows(mode, "advanced") && <SpacingField label={t("document.margins")} value={page.margins} onChange={(margins) => setPage({ margins }, "margins")} />}
          {modeAllows(mode, "advanced") && (
            <div className="studio-field-grid">
              <NumberField label={t("document.columns")} value={page.columns} min={1} max={3} onChange={(columns) => setPage({ columns }, "columns")} />
              <NumberField label={t("document.columnGap")} value={page.column_gap} min={0} max={40} suffix={t("brand.unitMm")} onChange={(column_gap) => setPage({ column_gap }, "columnGap")} />
            </div>
          )}
          {/* Titelseite gehört zur Seite (Nutzerentscheid 10.12.2026, vorher eigene Gruppe) */}
          <fieldset className="studio-fieldset">
            <legend className="field-label">{t("document.titlePage")}</legend>
            <CheckField label={t("document.titlePageEnabled")} checked={content.title_page.enabled} onChange={(enabled) => setContent({ ...content, title_page: { ...content.title_page, enabled } })} />
            {content.title_page.enabled && modeAllows(mode, "advanced") && (
              <>
                <ColorField label={t("document.titlePageBackground")} value={content.title_page.background} onChange={(background) => setContent({ ...content, title_page: { ...content.title_page, background } })} />
                <ConditionEditor value={content.title_page.visible_if ?? null} onChange={(visible_if) => setContent({ ...content, title_page: { ...content.title_page, visible_if } })} />
              </>
            )}
          </fieldset>
        </Section>

        <Section title={t("document.sections")} {...sectionProps("sections")}>
          <p className="field-help">{t("document.sectionsHelp")}</p>
          <ol className="studio-section-list">
            {sections.map((node, index) => (
              <li key={node.id} className={node.enabled === false ? "studio-section-item studio-section-item-off" : "studio-section-item"}>
                <input type="checkbox" checked={node.enabled !== false} aria-label={t("document.sectionEnabled", { name: label(node) })} onChange={(event) => setContent(updateNode(content, node.id, { enabled: event.target.checked }))} />
                <button type="button" className="studio-section-name" onClick={() => select(node.id)}>
                  {label(node)}
                </button>
                <button type="button" className="button-icon-soft button-icon-soft-sm" aria-label={t("structure.moveUp")} disabled={index === 0} onClick={() => setContent(moveWithinParent(content, node.id, -1))}>
                  ↑
                </button>
                <button type="button" className="button-icon-soft button-icon-soft-sm" aria-label={t("structure.moveDown")} disabled={index === sections.length - 1} onClick={() => setContent(moveWithinParent(content, node.id, 1))}>
                  ↓
                </button>
              </li>
            ))}
          </ol>
        </Section>

        <Section title={t("document.design")} {...sectionProps("design")}>
          <Field label={t("document.brand")} help={brandLocked ? t("document.brandLocked") : t("document.brandHelp")}>
            <Select value={brandId ?? ""} disabled={brandLocked} onChange={(event) => onBrandChange(event.target.value || null)}>
              <option value="">{t("document.brandDefault")}</option>
              {brands.map((brand) => (
                <option key={brand.id} value={brand.id}>
                  {brand.name}
                </option>
              ))}
            </Select>
          </Field>
          {modeAllows(mode, "advanced") && (
            <Field label={t("document.brandMode")} help={t("document.brandModeHelp")}>
              <Select value={brandMode} onChange={(event) => onBrandModeChange(event.target.value as "follow" | "pinned")}>
                <option value="follow">{t("document.brandFollow")}</option>
                <option value="pinned">{t("document.brandPinned")}</option>
              </Select>
            </Field>
          )}
          <div className="field-stack">
            <span className="field-label">{t("document.logo")}</span>
            <div className="studio-inline-actions">
              <button type="button" className="button-secondary" onClick={() => setLogoPicker(true)}>
                {overrides.logo_asset_id ? assets.find((asset) => asset.id === overrides.logo_asset_id)?.name ?? t("props.imageMissing") : t("document.logoFromBrand")}
              </button>
              {overrides.logo_asset_id && (
                <button type="button" className="button-ghost" onClick={() => setOverrides({ logo_asset_id: null }, "logo")}>
                  {t("document.reset")}
                </button>
              )}
            </div>
          </div>
          <ColorOverride label={t("document.primary")} value={overrides.primary} onChange={(primary) => setOverrides({ primary }, "primary")} />
          <ColorOverride label={t("document.secondary")} value={overrides.secondary} onChange={(secondary) => setOverrides({ secondary }, "secondary")} />
          <ColorOverride label={t("document.headingColor")} value={overrides.heading} onChange={(heading) => setOverrides({ heading }, "heading")} />
          <Field label={t("document.bodyFont")}>
            <Select value={overrides.body_font ?? ""} onChange={(event) => setOverrides({ body_font: event.target.value || null }, "bodyFont")}>
              <option value="">{t("document.fromBrand")}</option>
              {FONT_KEYS.map((key) => (
                <option key={key} value={key}>
                  {t(`font.${key}`)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t("document.headingFont")}>
            <Select value={overrides.heading_font ?? ""} onChange={(event) => setOverrides({ heading_font: event.target.value || null }, "headingFont")}>
              <option value="">{t("document.fromBrand")}</option>
              {FONT_KEYS.map((key) => (
                <option key={key} value={key}>
                  {t(`font.${key}`)}
                </option>
              ))}
            </Select>
          </Field>
          <AssetPicker open={logoPicker} onClose={() => setLogoPicker(false)} assets={assets} onAssetsChange={setAssets} canUpload={capabilities.manage_brand} defaultCategory="logo" onPick={(asset) => setOverrides({ logo_asset_id: asset.id }, "logo")} />
        </Section>

        <Section title={t("workspace.document.headerFooter")} {...sectionProps("headerFooter")}>
          {/* Studio P4: Kopf-/Fusszeile je Vorlage (wie im Erscheinungsbild / angepasst / ausgeblendet) */}
          <HeaderFooterSettings />
          {modeAllows(mode, "advanced") && (
          <>
            <p className="field-help">{t("document.mastersHelp")}</p>
            {content.masters.map((master) => (
              <fieldset key={master.id} className="studio-fieldset">
                <legend className="field-label">{master.name || t("document.masterName", { id: master.id })}</legend>
                {modeAllows(mode, "expert") && (
                  <>
                    <Field label={t("document.masterLabel")}>
                      <input value={master.name ?? ""} maxLength={120} onChange={(event) => setMaster(master.id, { name: event.target.value })} />
                    </Field>
                    <Field label={t("document.orientation")}>
                      <Select value={master.orientation ?? ""} onChange={(event) => setMaster(master.id, { orientation: (event.target.value || null) as PageMaster["orientation"] })}>
                        <option value="">{t("document.asPage")}</option>
                        <option value="portrait">{t("document.portrait")}</option>
                        <option value="landscape">{t("document.landscape")}</option>
                      </Select>
                    </Field>
                  </>
                )}
                <CheckField label={t("document.hasHeader")} checked={!!master.header} onChange={(checked) => setMaster(master.id, { header: checked ? { id: newNodeId(), type: "header", children: [] } : null })} />
                <CheckField label={t("document.hasFooter")} checked={!!master.footer} onChange={(checked) => setMaster(master.id, { footer: checked ? { id: newNodeId(), type: "footer", children: [] } : null })} />
              </fieldset>
            ))}
            {modeAllows(mode, "expert") && (
              <>
                <button type="button" className="button-secondary button-ghost" onClick={() => setContent({ ...content, masters: [...content.masters, { id: newNodeId(), name: t("document.newMaster"), header: null, footer: null, background: [] }] })}>
                  {t("document.addMaster")}
                </button>
                <Field label={t("document.firstPageMaster")} help={t("document.firstPageMasterHelp")}>
                  <Select value={settings.first_page_master ?? ""} onChange={(event) => setSettings({ first_page_master: event.target.value || null }, "firstPage")}>
                    <option value="">{t("document.sameAsOthers")}</option>
                    {content.masters.map((master) => (
                      <option key={master.id} value={master.id}>
                        {master.name || master.id}
                      </option>
                    ))}
                  </Select>
                </Field>
              </>
            )}
          </>
          )}
        </Section>

        <Section title={t("workspace.document.advanced")} {...sectionProps("advanced")}>
          <Field label={t("document.numbering")}>
            <Select value={settings.heading_numbering === null || settings.heading_numbering === undefined ? "" : settings.heading_numbering ? "on" : "off"} onChange={(event) => setSettings({ heading_numbering: event.target.value === "" ? null : event.target.value === "on" }, "numbering")}>
              <option value="">{t("document.fromBrand")}</option>
              <option value="on">{t("document.on")}</option>
              <option value="off">{t("document.off")}</option>
            </Select>
          </Field>
          <Field label={t("document.language")} help={t("document.languageHelp")}>
            <Select value={settings.language ?? ""} onChange={(event) => setSettings({ language: event.target.value || null }, "language")}>
              <option value="">{t("document.languageExport")}</option>
              {locales.map((code) => (
                <option key={code} value={code}>
                  {t(`language.${code}`)}
                </option>
              ))}
            </Select>
          </Field>
          <CheckField label={t("document.autoVerify")} help={t("document.autoVerifyHelp")} checked={settings.auto_verify_note} onChange={(auto_verify_note) => setSettings({ auto_verify_note }, "autoVerify")} />
          {settings.auto_verify_note && (
            <div className="studio-check-indent">
              <AutoVerifyOptions />
            </div>
          )}
          {modeAllows(mode, "advanced") && (
            <>
              <CheckField label={t("document.justify")} checked={settings.justify} onChange={(justify) => setSettings({ justify }, "justify")} />
              <CheckField label={t("document.hyphenate")} checked={settings.hyphenate} onChange={(hyphenate) => setSettings({ hyphenate }, "hyphenate")} />
            </>
          )}
        </Section>
      </fieldset>
    </div>
  );
}

function ColorOverride({ label, value, onChange }: { label: string; value: string | null | undefined; onChange: (value: string | null) => void }) {
  const t = useTranslations("documentStudio");
  return (
    <div className="field-stack">
      <span className="field-label">{label}</span>
      <div className="studio-color-custom">
        <ColorInput aria-label={label} value={value} onChange={onChange} />
        <span className="field-help">{value ?? t("document.fromBrand")}</span>
        {value && (
          <button type="button" className="button-ghost" onClick={() => onChange(null)}>
            {t("document.reset")}
          </button>
        )}
      </div>
    </div>
  );
}
