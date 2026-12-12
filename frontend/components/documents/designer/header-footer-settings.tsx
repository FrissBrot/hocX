"use client";

// Kopf- und Fusszeile je Vorlage (Studio P4, 1.15). Standard ist «Wie im Erscheinungsbild»
// (inkl. A4-Fusszeile aus 1.13). «Angepasst» hält nur die hier geänderten Felder fest, alle
// anderen folgen weiter dem Erscheinungsbild (Entscheid 9.12.2026). «Ausgeblendet» lässt die
// Kopf- bzw. Fusszeile in dieser Vorlage ganz weg. Gespeichert wird nur in
// `settings.brand_overrides` (Backend: layout.BrandOverrides, brand.apply_overrides).
// Einfach-Modus und Leiste «Dokument» nutzen denselben Baustein.
// Designer D1 (1.15): fertige Varianten als Karten (Entscheid 10.12.2026, erste Wahl «Wie im
// Erscheinungsbild» inkl. A4-Fusszeile). Eine Variante setzt nur ihre Felder fest (PRESETS), alles
// andere folgt weiter dem Erscheinungsbild; «Angepasst» zeigt die einzelnen Schalter. Neu ist das Feld
// «Logo-Position» (header_logo_position, «Logo mittig»).

import { useId, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { effectiveFooterValue, FOOTER_FIELDS, footerFields, footerValue, type FooterField } from "@/components/documents/brand-identity";
import { useDesigner } from "@/components/documents/designer/designer-context";
import { Badge } from "@/components/ui/badge";
import { SegmentedControl, useRadioGroupKeys } from "@/components/ui/segmented-control";
import type { BrandOverrides } from "@/lib/documents/layout";
import { useOrganizationDetailsValue } from "@/lib/organization-details";

export type HeaderFooterArea = "header" | "footer";
export type HeaderFooterMode = "brand" | "custom" | "hidden";
/** Karte der Variantenwahl: Modus oder eine der fertigen Varianten (PRESETS). */
export type HeaderFooterVariant = HeaderFooterMode | "logoLeft" | "logoCenter" | "titleOnly" | "textPages" | "pagesOnly" | "contact";

type FlagKey = "header_show_logo" | "header_show_title" | "header_show_date" | "header_line" | "footer_show_pages" | "footer_show_number" | "footer_line" | "footer_contact";

const FLAGS: Record<HeaderFooterArea, FlagKey[]> = {
  header: ["header_show_logo", "header_show_title", "header_show_date", "header_line"],
  footer: ["footer_show_pages", "footer_show_number", "footer_line", "footer_contact"],
};

// Alle Felder, die «Wie im Erscheinungsbild» für einen Bereich zurücksetzt
const AREA_KEYS: Record<HeaderFooterArea, (keyof BrandOverrides)[]> = {
  header: ["header_visible", ...FLAGS.header, "header_logo_position"],
  footer: ["footer_visible", ...FLAGS.footer, "footer_text", "footer_fields"],
};

const FLAG_LABEL: Record<FlagKey, string> = {
  header_show_logo: "headerLogo",
  header_show_title: "headerTitle",
  header_show_date: "headerDate",
  header_line: "headerLine",
  footer_show_pages: "footerPages",
  footer_show_number: "footerNumber",
  footer_line: "footerLine",
  footer_contact: "footerContact",
};

const isSet = (value: unknown) => value !== null && value !== undefined;

// Fertige Varianten (Design «Seite»): nur diese Felder gelten fest, der Rest folgt dem Erscheinungsbild
const PRESETS: Record<HeaderFooterArea, Partial<Record<HeaderFooterVariant, Partial<BrandOverrides>>>> = {
  header: {
    logoLeft: { header_show_logo: true, header_show_title: true, header_show_date: true, header_logo_position: "left" },
    logoCenter: { header_show_logo: true, header_show_title: true, header_show_date: true, header_logo_position: "center" },
    titleOnly: { header_show_logo: false, header_show_title: true, header_show_date: false },
  },
  footer: {
    textPages: { footer_show_number: true, footer_show_pages: true, footer_contact: false },
    pagesOnly: { footer_show_number: false, footer_show_pages: true, footer_contact: false },
    contact: { footer_contact: true, footer_show_pages: true },
  },
};

const VARIANTS: Record<HeaderFooterArea, HeaderFooterVariant[]> = {
  header: ["brand", "logoLeft", "logoCenter", "titleOnly", "hidden", "custom"],
  footer: ["brand", "textPages", "pagesOnly", "contact", "hidden", "custom"],
};

/** Gewählte Karte: Modus aus den Übersteuerungen; «Angepasst» mit genau den Feldern einer Variante
 * zeigt diese Variante. */
export function headerFooterVariant(overrides: BrandOverrides, area: HeaderFooterArea): HeaderFooterVariant {
  const mode = headerFooterMode(overrides, area);
  if (mode !== "custom") return mode;
  const set = AREA_KEYS[area].filter((key) => isSet(overrides[key]));
  for (const [variant, preset] of Object.entries(PRESETS[area]) as [HeaderFooterVariant, Partial<BrandOverrides>][]) {
    const keys = Object.keys(preset) as (keyof BrandOverrides)[];
    if (keys.length === set.length && keys.every((key) => overrides[key] === preset[key])) return variant;
  }
  return "custom";
}

/** Übersteuerungen nach der Wahl einer Variante: Felder des Bereichs leeren, dann die der Variante setzen. */
export function withHeaderFooterVariant(overrides: BrandOverrides, area: HeaderFooterArea, variant: HeaderFooterVariant): BrandOverrides {
  const preset = PRESETS[area][variant];
  if (!preset) return withHeaderFooterMode(overrides, area, variant as HeaderFooterMode);
  return { ...withHeaderFooterMode(overrides, area, "brand"), ...preset };
}

/** Kleines Schema einer Variante (nur Optik, aria-hidden). */
function VariantSketch({ variant }: { variant: HeaderFooterVariant }) {
  const parts: Partial<Record<HeaderFooterVariant, ReactNode>> = {
    logoLeft: (
      <>
        <span className="studio-hf-logo" />
        <span className="studio-hf-title" />
        <span className="studio-hf-line" />
      </>
    ),
    logoCenter: (
      <>
        <span className="studio-hf-line" />
        <span className="studio-hf-logo" />
        <span className="studio-hf-line" />
      </>
    ),
    titleOnly: <span className="studio-hf-title" />,
    textPages: (
      <>
        <span className="studio-hf-line" />
        <span className="studio-hf-line" />
        <span className="studio-hf-line" />
      </>
    ),
    pagesOnly: (
      <>
        <span className="studio-hf-line" />
        <span className="studio-hf-line" />
      </>
    ),
    contact: (
      <>
        <span className="studio-hf-title" />
        <span className="studio-hf-line" />
      </>
    ),
    hidden: null,
  };
  if (!(variant in parts)) return null;
  return (
    <span className={`studio-hf-sketch studio-hf-sketch-${variant}`} aria-hidden="true">
      {parts[variant]}
    </span>
  );
}

/** Modus eines Bereichs aus den gespeicherten Übersteuerungen (ohne lokal geöffnetes «Angepasst»). */
export function headerFooterMode(overrides: BrandOverrides, area: HeaderFooterArea): HeaderFooterMode {
  if (overrides[`${area}_visible`] === false) return "hidden";
  return AREA_KEYS[area].some((key) => key !== `${area}_visible` && isSet(overrides[key])) ? "custom" : "brand";
}

/** Übersteuerungen nach einem Moduswechsel: «Wie im Erscheinungsbild» löscht alle Felder des
 * Bereichs, «Ausgeblendet» setzt nur die Sichtbarkeit (angepasste Felder bleiben für später). */
export function withHeaderFooterMode(overrides: BrandOverrides, area: HeaderFooterArea, mode: HeaderFooterMode): BrandOverrides {
  const next: BrandOverrides = { ...overrides };
  if (mode === "brand") for (const key of AREA_KEYS[area]) next[key] = null as never;
  else next[`${area}_visible`] = mode === "hidden" ? false : null;
  return next;
}

/** Ein/Aus-Zeile im Stil des Einfach-Modus; `extra` z. B. Hinweis «Angepasst» und Zurücksetzen. */
export function SwitchRow({ label, help, on, disabled, onToggle, extra }: { label: string; help?: string; on: boolean; disabled?: boolean; onToggle: () => void; extra?: ReactNode }) {
  return (
    <div className="studio-simple-switch-row">
      <span className="studio-simple-switch-text">
        <span>{label}</span>
        {help ? <span className="field-help">{help}</span> : null}
      </span>
      {extra}
      <button type="button" role="switch" aria-checked={on} aria-label={label} className={on ? "studio-simple-switch studio-simple-switch-on" : "studio-simple-switch"} disabled={disabled} onClick={onToggle}>
        <span className="studio-simple-switch-knob" />
      </button>
    </div>
  );
}

/** Kartenwahl einer Variante; Tastatur wie eine Radio-Gruppe (Pfeile, Pos1/Ende). */
function VariantCards({ area, variant, title, disabled, onChange }: { area: HeaderFooterArea; variant: HeaderFooterVariant; title: string; disabled: boolean; onChange: (variant: HeaderFooterVariant) => void }) {
  const t = useTranslations("documentStudio");
  const labelId = useId();
  const options = VARIANTS[area];
  const keys = useRadioGroupKeys(options.length, options.indexOf(variant), (index) => onChange(options[index]), () => disabled);
  return (
    <>
      <span className="field-label" id={labelId}>
        {title}
      </span>
      <div className="studio-hf-variants" role="radiogroup" aria-labelledby={labelId}>
        {options.map((value, index) => (
          <button
            key={value}
            type="button"
            role="radio"
            aria-checked={variant === value}
            className={variant === value ? "studio-hf-variant studio-variant-active" : "studio-hf-variant"}
            disabled={disabled}
            onClick={() => onChange(value)}
            {...keys(index)}
          >
            <VariantSketch variant={value} />
            <span>{t(`headerFooter.variant.${area}.${value}`)}</span>
          </button>
        ))}
      </div>
    </>
  );
}

export function HeaderFooterSettings() {
  const t = useTranslations("documentStudio");
  const tIdentity = useTranslations("documentStudio.identity");
  const { content, setContent, brand, editable } = useDesigner();
  const organizationDetails = useOrganizationDetailsValue();
  const overrides: BrandOverrides = content.settings.brand_overrides ?? {};
  const profile = (brand.tokens.layout?.header_footer ?? {}) as Record<string, unknown>;
  // «Angepasst» gewählt, aber noch nichts geändert bzw. Felder einer Variante: Schalter trotzdem zeigen
  const [opened, setOpened] = useState<Record<HeaderFooterArea, boolean>>({ header: false, footer: false });

  const save = (next: BrandOverrides, key: string) => setContent({ ...content, settings: { ...content.settings, brand_overrides: next } }, `overrides:headerFooter:${key}`);
  const set = (patch: Partial<BrandOverrides>, key: string) => save({ ...overrides, ...patch }, key);

  const variantOf = (area: HeaderFooterArea): HeaderFooterVariant => (opened[area] && headerFooterMode(overrides, area) !== "hidden" ? "custom" : headerFooterVariant(overrides, area));
  const changeVariant = (area: HeaderFooterArea, variant: HeaderFooterVariant) => {
    setOpened((current) => ({ ...current, [area]: variant === "custom" }));
    // «Angepasst» behält die Felder der bisherigen Variante als Ausgangspunkt
    if (variant === "custom") {
      if (headerFooterMode(overrides, area) === "hidden") save(withHeaderFooterMode(overrides, area, "custom"), `${area}Mode`);
      return;
    }
    save(withHeaderFooterVariant(overrides, area, variant), `${area}Mode`);
  };
  const logoCenter = (overrides.header_logo_position ?? profile.header_logo_position) === "center";

  // Profilwert: Schalter sind Standard an, ausser die A4-Fusszeile (Standard aus)
  const profileFlag = (key: FlagKey) => (key === "footer_contact" ? profile[key] === true : profile[key] !== false);
  const flag = (key: FlagKey) => (isSet(overrides[key]) ? overrides[key] === true : profileFlag(key));
  const profileFields = footerFields(brand.tokens);
  const fields = (overrides.footer_fields as FooterField[] | null | undefined) ?? profileFields;
  const profileText = String(profile.footer_text ?? "");

  const changed = (key: keyof BrandOverrides, label: string) =>
    isSet(overrides[key]) ? (
      <span className="studio-inline-actions">
        <Badge variant="info">{t("headerFooter.changed")}</Badge>
        <button type="button" className="button-ghost" disabled={!editable} aria-label={t("headerFooter.resetField", { field: label })} onClick={() => set({ [key]: null }, `reset:${key}`)}>
          {t("headerFooter.reset")}
        </button>
      </span>
    ) : null;

  const toggleField = (field: FooterField) => {
    const current = new Set(fields);
    if (current.has(field)) current.delete(field);
    else current.add(field);
    set({ footer_fields: FOOTER_FIELDS.filter((item) => current.has(item)) }, "footerFields");
  };

  return (
    <div className="studio-fieldset">
      {(["header", "footer"] as const).map((area) => {
        const variant = variantOf(area);
        const title = t(`simple.page.${area}`);
        return (
          <div key={area} className="field-stack" data-testid={`header-footer-${area}`}>
            <VariantCards area={area} variant={variant} title={title} disabled={!editable} onChange={(value) => changeVariant(area, value)} />
            <span className="field-help">{t(`headerFooter.variantHelp.${variant === "brand" || variant === "hidden" || variant === "custom" ? variant : "preset"}`)}</span>
            {variant === "custom" && (
              <>
                <div className="studio-simple-switch-list">
                  {FLAGS[area].map((key) => {
                    const label = t(`simple.page.${FLAG_LABEL[key]}`);
                    return <SwitchRow key={key} label={label} on={flag(key)} disabled={!editable} onToggle={() => set({ [key]: !flag(key) }, key)} extra={changed(key, label)} />;
                  })}
                </div>
                {area === "header" && flag("header_show_logo") && (
                  <div className="field-stack">
                    <span className="field-label">{t("headerFooter.logoPosition")}</span>
                    <SegmentedControl<"left" | "center">
                      aria-label={t("headerFooter.logoPosition")}
                      value={logoCenter ? "center" : "left"}
                      onChange={(value) => set({ header_logo_position: value }, "logoPosition")}
                      options={(["left", "center"] as const).map((value) => ({ value, label: t(`headerFooter.logoPositionValue.${value}`), disabled: !editable }))}
                    />
                    {changed("header_logo_position", t("headerFooter.logoPosition"))}
                  </div>
                )}
                {area === "footer" && flag("footer_contact") && (
                  <fieldset className="studio-fieldset">
                    <legend className="field-label">{t("headerFooter.contactFields")}</legend>
                    {FOOTER_FIELDS.map((field) => {
                      // Leer im Erscheinungsbild folgt den Organisationsangaben (1.15); ohne deren Kenntnis
                      // (kein settings.manage) nur der eigene Wert des Profils
                      const value = organizationDetails ? effectiveFooterValue(brand.tokens, field, organizationDetails) : footerValue(brand.tokens, field);
                      return (
                        <label key={field} className="studio-inline-check">
                          <input type="checkbox" checked={fields.includes(field)} disabled={!editable} onChange={() => toggleField(field)} />
                          <span>{tIdentity(`footer.field.${field}`)}</span>
                          {field !== "text" && !value.trim() ? <span className="field-help">{t("headerFooter.emptyInBrand")}</span> : null}
                        </label>
                      );
                    })}
                    {changed("footer_fields", t("headerFooter.contactFields"))}
                    <span className="field-help">{t("headerFooter.contactFieldsHelp")}</span>
                  </fieldset>
                )}
                {area === "footer" && (
                  <div className="field-stack">
                    <label className="field-stack">
                      <span className="field-label">{t("simple.page.footerText")}</span>
                      <input value={overrides.footer_text ?? profileText} maxLength={300} disabled={!editable} onChange={(event) => set({ footer_text: event.target.value }, "footerText")} />
                    </label>
                    {changed("footer_text", t("simple.page.footerText"))}
                  </div>
                )}
              </>
            )}
          </div>
        );
      })}
    </div>
  );
}
