"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ColorInput, ContrastHint, normalizeHex } from "@/components/ui/color-input";
import { useToast } from "@/contexts/toast-context";
import { isLowContrastPrimary } from "@/lib/color/image-palette";
import { useImagePalette } from "@/lib/color/use-image-palette";
import { studioApi, type Brand } from "@/lib/documents/api";
import { deriveBrandColors } from "@/lib/documents/brand-colors";
import type { BrandTokens } from "@/lib/documents/layout";

import { SetupLinkCard } from "../setup-parts";
import { SetupPreview, type SetupLetterFont, type SetupLetterLayout } from "../setup-preview";
import { SetupStepForm, type SetupStepProps } from "../setup-step-form";

/**
 * Erscheinungsbild im Assistenten (Design «hocX Einrichtung», Schritt «brand»): Hauptfarbe aus einer
 * Auswahl (oder eigene), Schrift für Titel und Aufbau. Speichert ins Standard-Erscheinungsbild
 * (PATCH /api/document-brands/{id}, Recht settings.manage); alles Weitere im Document Studio.
 * Die Farben sind Dokumentfarben (Daten fürs PDF), keine UI-Farben.
 */
export const BRAND_COLORS = [
  { id: "navy", value: "#1F3A6E" }, // design-ok: Dokumentfarbe (Daten)
  { id: "forest", value: "#2E6B45" }, // design-ok: Dokumentfarbe (Daten)
  { id: "bordeaux", value: "#7A2236" }, // design-ok: Dokumentfarbe (Daten)
  { id: "petrol", value: "#1E6470" }, // design-ok: Dokumentfarbe (Daten)
  { id: "anthracite", value: "#33363D" }, // design-ok: Dokumentfarbe (Daten)
] as const;
export const BRAND_FONTS: SetupLetterFont[] = ["liberation_serif", "inter", "liberation_sans"];
export const BRAND_LAYOUTS: SetupLetterLayout[] = ["classic", "modern", "compact"];

type BrandChoice = { color: string; font: SetupLetterFont; layout: SetupLetterLayout };

/** Aktuelle Wahl aus einem Erscheinungsbild ablesen (unbekannte Werte: nächstliegende Vorgabe). */
export function brandChoiceFrom(tokens: BrandTokens | null | undefined): BrandChoice {
  const color = normalizeHex(tokens?.colors?.primary) ?? BRAND_COLORS[0].value;
  const builtin = tokens?.typography?.heading?.builtin;
  const font = (BRAND_FONTS as string[]).includes(builtin ?? "") ? (builtin as SetupLetterFont) : "inter";
  const layout: SetupLetterLayout =
    (tokens?.layout?.margins?.top ?? 20) <= 15 ? "compact" : tokens?.layout?.heading_style === "bar" ? "modern" : "classic";
  return { color, font, layout };
}

/** Neue Tokens aus der Wahl: Farbe (abgeleitete Töne wie im Brand Studio), Titelschrift, Aufbau. */
export function brandTokensWith(tokens: BrandTokens, choice: BrandChoice): BrandTokens {
  const next = structuredClone(tokens);
  const secondary = next.colors.secondary ?? choice.color;
  const derived = next.derive_colors !== false ? deriveBrandColors(choice.color, secondary) : {};
  next.colors = Object.assign({}, next.colors, derived, { primary: choice.color });
  next.typography = { ...next.typography, heading: { ...next.typography.heading, builtin: choice.font, asset_ids: [] } };
  const compact = choice.layout === "compact";
  next.layout = {
    ...next.layout,
    heading_style: choice.layout === "modern" ? "bar" : "underline",
    table_style: choice.layout === "modern" ? "zebra" : compact ? "minimal" : "lines",
    margins: compact ? { top: 15, right: 15, bottom: 15, left: 15 } : next.layout.margins.top <= 15 ? { top: 22, right: 20, bottom: 22, left: 20 } : next.layout.margins,
  };
  return next;
}

export function BrandStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.brand");
  const tc = useTranslations("common");
  const showToast = useToast();
  // Logo aus Schritt «Organisation» (ctx.tenant ist nach dem Speichern frisch, die Sitzung nicht)
  const logoUrl = ctx.tenant.profile_image_url ?? null;
  const logoColors = useImagePalette(logoUrl).filter((value) => !BRAND_COLORS.some((entry) => entry.value === value));
  const colorName = useId();
  const fontName = useId();
  const layoutName = useId();
  const [brand, setBrand] = useState<Brand | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [choice, setChoice] = useState<BrandChoice>(() => brandChoiceFrom(null));
  const [touched, setTouched] = useState(false);
  // Wahl, die schon vor dem Laden getroffen wurde, nicht mit dem gespeicherten Stand überschreiben
  const touchedRef = useRef(false);

  useEffect(() => {
    let active = true;
    studioApi
      .brands()
      .then((list) => {
        if (!active) return;
        const found = (list ?? []).find((entry) => entry.is_default && !entry.archived) ?? (list ?? [])[0] ?? null;
        setBrand(found);
        if (found && !touchedRef.current) setChoice(brandChoiceFrom(found.tokens));
      })
      .catch(() => active && setLoadFailed(true));
    return () => {
      active = false;
    };
  }, []);

  function update(next: Partial<BrandChoice>) {
    setChoice((current) => ({ ...current, ...next }));
    touchedRef.current = true;
    setTouched(true);
  }

  const presetColor = BRAND_COLORS.find((entry) => entry.value === choice.color)?.id ?? (logoColors.includes(choice.color) ? "logo" : "custom");
  return (
    <SetupStepForm
      ctx={ctx}
      submitDisabled={!brand && !loadFailed}
      onSubmit={async () => {
        if (!brand || !touched) return true;
        const saved = await studioApi.updateBrand(brand.id, {
          lock_version: brand.lock_version,
          tokens: brandTokensWith(brand.tokens, choice),
          note: t("revisionNote"),
        });
        setBrand(saved);
        showToast(t("saved"), "success");
        return true;
      }}
      preview={<SetupPreview kind="letter" tenant={ctx.tenant} step={ctx.step.key} letter={{ ...choice, title: undefined }} />}
    >
      <p className="muted setup-step-intro">{t("intro")}</p>
      <fieldset className="setup-brand-fieldset">
        <legend className="field-label">{t("color")}</legend>
        <div className="setup-swatches">
          {BRAND_COLORS.map((entry) => (
            <label key={entry.id} className={`setup-swatch${presetColor === entry.id ? " setup-swatch-active" : ""}`}>
              <input type="radio" name={colorName} checked={presetColor === entry.id} onChange={() => update({ color: entry.value })} />
              <span className="setup-swatch-color" style={{ background: entry.value }} aria-hidden="true" />
              <span>{t(`colors.${entry.id}`)}</span>
            </label>
          ))}
          <span className="setup-swatch setup-swatch-custom">
            <ColorInput
              value={choice.color}
              onChange={(value) => update({ color: value })}
              aria-label={t("colorCustom")}
              swatches={BRAND_COLORS.map((entry) => ({ value: entry.value, label: t(`colors.${entry.id}`) }))}
              suggestionsFromImage={logoUrl}
              contrastHint
            />
            <span>{presetColor === "custom" ? t("colorCustomActive") : t("colorCustom")}</span>
          </span>
        </div>
        {logoColors.length ? (
          <div className="setup-logo-colors" role="group" aria-label={tc("colorField.logoColors")}>
            <span className="field-help" aria-hidden="true">{tc("colorField.logoColors")}</span>
            <div className="setup-swatches">
              {logoColors.map((value) => {
                const low = isLowContrastPrimary(value);
                return (
                  <label key={value} className={`setup-swatch${choice.color === value ? " setup-swatch-active" : ""}`}>
                    <input
                      type="radio"
                      name={colorName}
                      checked={choice.color === value}
                      aria-label={low ? tc("colorField.logoColorLow", { hex: value }) : tc("colorField.logoColor", { hex: value })}
                      onChange={() => update({ color: value })}
                    />
                    <span className={`setup-swatch-color${low ? " setup-swatch-color-low" : ""}`} style={{ background: value }} aria-hidden="true" />
                    <span className="setup-swatch-hex" aria-hidden="true">{value}</span>
                  </label>
                );
              })}
            </div>
          </div>
        ) : null}
        <ContrastHint value={choice.color} onApply={(value) => update({ color: value })} />
        <span className="field-help">{t("colorHelp")}</span>
      </fieldset>
      <fieldset className="setup-brand-fieldset">
        <legend className="field-label">{t("font")}</legend>
        <div className="setup-segmented">
          {BRAND_FONTS.map((font) => (
            <label key={font} className={`setup-segment-option setup-pv-font-${font}${choice.font === font ? " setup-segment-option-active" : ""}`}>
              <input type="radio" name={fontName} checked={choice.font === font} onChange={() => update({ font })} />
              <span>{t(`fonts.${font}`)}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset className="setup-choice-list setup-choice-row">
        <legend className="field-label">{t("layout")}</legend>
        {BRAND_LAYOUTS.map((layout) => (
          <label key={layout} className={`setup-choice${choice.layout === layout ? " setup-choice-active" : ""}`}>
            <input type="radio" name={layoutName} checked={choice.layout === layout} onChange={() => update({ layout })} />
            <span className="setup-choice-text">
              <strong>{t(`layouts.${layout}.title`)}</strong>
              <span className="muted">{t(`layouts.${layout}.desc`)}</span>
            </span>
          </label>
        ))}
      </fieldset>
      {loadFailed ? <p className="muted">{t("loadFailed")}</p> : null}
      <SetupLinkCard title={t("moreTitle")} description={t("hint")} href="/documents/brand" label={t("open")} />
    </SetupStepForm>
  );
}
