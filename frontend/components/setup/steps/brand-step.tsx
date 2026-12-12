"use client";

import { type MouseEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { BrandIdentity, withIdentityDefaults } from "@/components/documents/brand-identity";
import { Select } from "@/components/ui/select";

import { ColorInput, ContrastHint, normalizeHex } from "@/components/ui/color-input";
import { useToast } from "@/contexts/toast-context";
import { isLowContrastPrimary } from "@/lib/color/image-palette";
import { useImagePalette } from "@/lib/color/use-image-palette";
import { apiErrorMessage, previewDocument, studioApi, type Brand, type DocumentAsset } from "@/lib/documents/api";
import { deriveBrandColors } from "@/lib/documents/brand-colors";
import type { BrandTokens } from "@/lib/documents/layout";

import { SetupLinkCard } from "../setup-parts";
import type { SetupLetterFont, SetupLetterLayout } from "../setup-preview";
import { SetupStepForm, type SetupStepProps } from "../setup-step-form";

/**
 * Erscheinungsbild im Assistenten (Design «hocX Einrichtung», Schritt «brand»): Hauptfarbe aus einer
 * Auswahl (oder eigene), Schrift für Titel und Aufbau, dazu optional (1.13) Logos, Schriften,
 * A4-Fusszeile und Briefpapier (gemeinsamer Baustein BrandIdentity wie im Brand Studio). Die
 * Vorschau rendert ein echtes Dokument aus dem Katalog mit den ungespeicherten Werten. Speichert
 * ins Standard-Erscheinungsbild (PATCH /api/document-brands/{id}, Recht settings.manage).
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

// font null: Schrift kommt aus dem Abschnitt «Schriften» (eigene Datei o. ä.), nicht aus der Kurzwahl
type BrandChoice = { color: string; font: SetupLetterFont | null; layout: SetupLetterLayout };

// Katalog-Dokumente für die Vorschau im eigenen CI/CD (examples.py)
export const PREVIEW_EXAMPLES = [
  { key: "atlas", type: "protocol", design: "atlas" },
  { key: "kreide-invitation", type: "invitation", design: "kreide" },
  { key: "signal-todos", type: "todos", design: "signal" },
] as const;
const PREVIEW_DEBOUNCE_MS = 600;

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
  if (choice.font) next.typography = { ...next.typography, heading: { ...next.typography.heading, builtin: choice.font, asset_ids: [] } };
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
  const tw = useTranslations("setup.wizard.step");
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
  // Arbeitskopie für Logos, Schriften, Fusszeile, Briefpapier (null bis geladen)
  const [identity, setIdentity] = useState<BrandTokens | null>(null);
  const [assets, setAssets] = useState<DocumentAsset[]>([]);
  const [previewKey, setPreviewKey] = useState<string>(PREVIEW_EXAMPLES[0].key);
  const [previewPage, setPreviewPage] = useState<string | null>(null);
  const [previewError, setPreviewError] = useState("");
  const ts = useTranslations("documentStudio");
  const draft = useMemo(() => (identity ? brandTokensWith(identity, choice) : null), [identity, choice]);

  useEffect(() => {
    let active = true;
    studioApi
      .brands()
      .then((list) => {
        if (!active) return;
        const found = (list ?? []).find((entry) => entry.is_default && !entry.archived) ?? (list ?? [])[0] ?? null;
        setBrand(found);
        if (found && !touchedRef.current) {
          setChoice(brandChoiceFrom(found.tokens));
          setIdentity(withIdentityDefaults(found.tokens));
        }
      })
      .catch(() => active && setLoadFailed(true));
    studioApi
      .assets()
      .then((list) => active && setAssets(list ?? []))
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);

  // Vorschau: echtes Katalog-Dokument mit den ungespeicherten Werten (wie später beim Import)
  const previewSource = JSON.stringify([draft, previewKey]);
  useEffect(() => {
    if (!draft) return;
    const example = PREVIEW_EXAMPLES.find((item) => item.key === previewKey) ?? PREVIEW_EXAMPLES[0];
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      previewDocument({ document_type: example.type, example_key: example.key, brand_tokens: draft, data_mode: "sample" }, 1, controller.signal)
        .then((result) => {
          setPreviewPage(result.pages[0] ?? null);
          setPreviewError("");
        })
        .catch((reason) => {
          if (!controller.signal.aborted) setPreviewError(apiErrorMessage(reason, t("previewFailed")));
        });
    }, PREVIEW_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- previewSource fasst draft und previewKey zusammen
  }, [previewSource]);

  function changeIdentity(mutator: (tokens: BrandTokens) => void) {
    setIdentity((current) => {
      if (!current) return current;
      const next = structuredClone(current);
      mutator(next);
      // Eine im Abschnitt «Schriften» gewählte Titelschrift gilt statt der Kurzwahl
      if (JSON.stringify(next.typography.heading) !== JSON.stringify(current.typography.heading)) setChoice((value) => ({ ...value, font: null }));
      return next;
    });
    touchedRef.current = true;
    setTouched(true);
  }



  function update(next: Partial<BrandChoice>) {
    setChoice((current) => ({ ...current, ...next }));
    touchedRef.current = true;
    setTouched(true);
  }

  /** Wahl ins Standard-Erscheinungsbild schreiben (ohne den Schritt abzuschliessen). */
  async function saveBrand(current: Brand) {
    const saved = await studioApi.updateBrand(current.id, {
      lock_version: current.lock_version,
      tokens: brandTokensWith(identity ?? current.tokens, choice),
      note: t("revisionNote"),
    });
    setBrand(saved);
    touchedRef.current = false;
    setTouched(false);
    showToast(t("saved"), "success");
  }

  // «Erscheinungsbild öffnen» (neuer Tab): eine ungespeicherte Wahl erst speichern, sonst zeigt das
  // Document Studio noch den alten Stand (Befund 1.15: Logofarbe «nicht übernommen»). Der Tab öffnet
  // sofort (Klick des Nutzers, kein Pop-up-Blocker) und lädt die Seite erst nach dem Speichern.
  function openStudio(event: MouseEvent<HTMLAnchorElement>) {
    if (!brand || !touched) return;
    event.preventDefault();
    const href = event.currentTarget.href;
    const tab = window.open("", "_blank");
    if (tab) tab.opener = null;
    saveBrand(brand)
      .then(() => {
        if (tab) tab.location.href = href;
        else window.open(href, "_blank", "noopener");
      })
      .catch((reason) => {
        tab?.close();
        showToast(apiErrorMessage(reason, tw("failed")), "error");
      });
  }

  const presetColor = BRAND_COLORS.find((entry) => entry.value === choice.color)?.id ?? (logoColors.includes(choice.color) ? "logo" : "custom");
  return (
    <SetupStepForm
      ctx={ctx}
      submitDisabled={!brand && !loadFailed}
      onSubmit={async () => {
        if (!brand || !touched) return true;
        await saveBrand(brand);
        return true;
      }}
      preview={
        <aside className="setup-preview setup-preview-document" aria-label={t("previewLabel")}>
          <span className="setup-preview-label">{t("previewLabel")}</span>
          <label className="field-stack">
            <span className="field-label">{t("previewDocument")}</span>
            <Select value={previewKey} onChange={(event) => setPreviewKey(event.target.value)}>
              {PREVIEW_EXAMPLES.map((item) => (
                <option key={item.key} value={item.key}>
                  {ts("catalog.designName", { type: ts(`docType.${item.type}`), design: ts(`examples.items.${item.design}.name`) })}
                </option>
              ))}
            </Select>
          </label>
          {previewPage ? (
            // eslint-disable-next-line @next/next/no-img-element -- gerenderte Vorschauseite (data-URL)
            <img className="setup-brand-preview-page" src={previewPage} alt={t("previewAlt")} />
          ) : (
            <span className="setup-brand-preview-page setup-brand-preview-loading muted">{t("previewLoading")}</span>
          )}
          {previewError ? <span className="field-help">{previewError}</span> : <span className="field-help">{t("previewHelp")}</span>}
        </aside>
      }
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
      {identity ? (
        <div className="setup-brand-more" role="group" aria-label={t("moreSections")}>
          <p className="field-help">{t("moreSectionsHelp")}</p>
          <BrandIdentity
            tokens={brandTokensWith(identity, choice)}
            onChange={changeIdentity}
            assets={assets}
            onAssetsChange={setAssets}
            renderSection={(section, title, body) => (
              <details className="setup-brand-details" data-section={section}>
                <summary className="setup-brand-summary">{title}</summary>
                <div className="setup-brand-details-body">{body}</div>
              </details>
            )}
          />
        </div>
      ) : null}
      {loadFailed ? <p className="muted">{t("loadFailed")}</p> : null}
      <SetupLinkCard title={t("moreTitle")} description={t("hint")} href="/documents/brand" label={t("open")} onOpen={openStudio} />
    </SetupStepForm>
  );
}
