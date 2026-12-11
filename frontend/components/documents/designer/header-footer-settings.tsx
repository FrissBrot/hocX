"use client";

// Kopf- und Fusszeile je Vorlage (Studio P4, 1.15). Standard ist «Wie im Erscheinungsbild»
// (inkl. A4-Fusszeile aus 1.13). «Angepasst» hält nur die hier geänderten Felder fest, alle
// anderen folgen weiter dem Erscheinungsbild (Entscheid 9.12.2026). «Ausgeblendet» lässt die
// Kopf- bzw. Fusszeile in dieser Vorlage ganz weg. Gespeichert wird nur in
// `settings.brand_overrides` (Backend: layout.BrandOverrides, brand.apply_overrides).
// Einfach-Modus und Leiste «Dokument» nutzen denselben Baustein; spätere Varianten (Designer
// D1, z. B. «Logo mittig») kommen als weitere Felder dazu.

import { useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { effectiveFooterValue, FOOTER_FIELDS, footerFields, footerValue, type FooterField } from "@/components/documents/brand-identity";
import { useDesigner } from "@/components/documents/designer/designer-context";
import { Badge } from "@/components/ui/badge";
import { SegmentedControl } from "@/components/ui/segmented-control";
import type { BrandOverrides } from "@/lib/documents/layout";
import { useOrganizationDetailsValue } from "@/lib/organization-details";

export type HeaderFooterArea = "header" | "footer";
export type HeaderFooterMode = "brand" | "custom" | "hidden";

type FlagKey = "header_show_logo" | "header_show_title" | "header_show_date" | "header_line" | "footer_show_pages" | "footer_show_number" | "footer_line" | "footer_contact";

const FLAGS: Record<HeaderFooterArea, FlagKey[]> = {
  header: ["header_show_logo", "header_show_title", "header_show_date", "header_line"],
  footer: ["footer_show_pages", "footer_show_number", "footer_line", "footer_contact"],
};

// Alle Felder, die «Wie im Erscheinungsbild» für einen Bereich zurücksetzt
const AREA_KEYS: Record<HeaderFooterArea, (keyof BrandOverrides)[]> = {
  header: ["header_visible", ...FLAGS.header],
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

export function HeaderFooterSettings() {
  const t = useTranslations("documentStudio");
  const tIdentity = useTranslations("documentStudio.identity");
  const { content, setContent, brand, editable } = useDesigner();
  const organizationDetails = useOrganizationDetailsValue();
  const overrides: BrandOverrides = content.settings.brand_overrides ?? {};
  const profile = (brand.tokens.layout?.header_footer ?? {}) as Record<string, unknown>;
  // «Angepasst» gewählt, aber noch nichts geändert: Felder trotzdem zeigen
  const [opened, setOpened] = useState<Record<HeaderFooterArea, boolean>>({ header: false, footer: false });

  const save = (next: BrandOverrides, key: string) => setContent({ ...content, settings: { ...content.settings, brand_overrides: next } }, `overrides:headerFooter:${key}`);
  const set = (patch: Partial<BrandOverrides>, key: string) => save({ ...overrides, ...patch }, key);

  const modeOf = (area: HeaderFooterArea): HeaderFooterMode => {
    const stored = headerFooterMode(overrides, area);
    return stored === "brand" && opened[area] ? "custom" : stored;
  };
  const changeMode = (area: HeaderFooterArea, mode: HeaderFooterMode) => {
    setOpened((current) => ({ ...current, [area]: mode === "custom" }));
    save(withHeaderFooterMode(overrides, area, mode), `${area}Mode`);
  };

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
        const mode = modeOf(area);
        const title = t(`simple.page.${area}`);
        return (
          <div key={area} className="field-stack" data-testid={`header-footer-${area}`}>
            <span className="field-label">{title}</span>
            <SegmentedControl<HeaderFooterMode>
              aria-label={title}
              value={mode}
              onChange={(next) => changeMode(area, next)}
              options={(["brand", "custom", "hidden"] as const).map((value) => ({ value, label: t(`headerFooter.mode.${value}`), disabled: !editable }))}
            />
            <span className="field-help">{t(`headerFooter.modeHelp.${mode}`)}</span>
            {mode === "custom" && (
              <>
                <div className="studio-simple-switch-list">
                  {FLAGS[area].map((key) => {
                    const label = t(`simple.page.${FLAG_LABEL[key]}`);
                    return <SwitchRow key={key} label={label} on={flag(key)} disabled={!editable} onToggle={() => set({ [key]: !flag(key) }, key)} extra={changed(key, label)} />;
                  })}
                </div>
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
