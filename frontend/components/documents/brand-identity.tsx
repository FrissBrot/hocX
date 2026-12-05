"use client";

// Erscheinungsbild-Bausteine, die Einrichtung (Schritt «Erscheinungsbild») und Brand Studio
// gemeinsam nutzen (1.13): Logos (Haupt, dunkler Hintergrund, Signet), Schriften (mitgelieferte
// oder eigene Datei mit Lizenzbestätigung), A4-Fusszeile (Felder je ein/aus) und Briefpapier
// (Bild oder PDF für Seite 1 und Folgeseiten, Satzspiegel). Alles schreibt nur in die Tokens des
// Brand-Profils (``onChange``); gespeichert wird vom Aufrufer. Uploads gehen über die normale
// Asset-Pipeline (Magic Bytes, Virenscan, Grenzen; PDF/WOFF werden im Render-Worker verarbeitet).

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { Select } from "@/components/ui/select";
import { useToast } from "@/contexts/toast-context";
import { registerDocumentFonts } from "@/components/documents/designer/brand-preview";
import { apiErrorMessage, studioApi, type DocumentAsset } from "@/lib/documents/api";
import { BUILTIN_FONTS, builtinFont } from "@/lib/documents/builtin-fonts";
import type { BrandTokens } from "@/lib/documents/layout";

export type BrandIdentitySection = "logos" | "fonts" | "footer" | "stationery";
export const BRAND_IDENTITY_SECTIONS: BrandIdentitySection[] = ["logos", "fonts", "footer", "stationery"];

export const LOGO_SLOTS = ["logo", "logo_alt", "logo_mark"] as const;
export type LogoSlot = (typeof LOGO_SLOTS)[number];
export const FOOTER_FIELDS = ["address", "phone", "email", "website", "iban", "uid", "text"] as const;
export type FooterField = (typeof FOOTER_FIELDS)[number];

const FONT_ACCEPT = ".ttf,.otf,.woff,.woff2";
const IMAGE_ACCEPT = "image/png,image/jpeg,image/webp";
const STATIONERY_ACCEPT = "image/png,image/jpeg,image/webp,application/pdf";
const MARGIN_SIDES = ["top", "right", "bottom", "left"] as const;
const DEFAULT_STATIONERY_MARGINS = { top: 45, right: 20, bottom: 25, left: 25 };

type Mutator = (tokens: BrandTokens) => void;

type Props = {
  tokens: BrandTokens;
  onChange: (mutator: Mutator) => void;
  assets: DocumentAsset[];
  onAssetsChange: (assets: DocumentAsset[]) => void;
  disabled?: boolean;
  sections?: BrandIdentitySection[];
  // Rahmen je Abschnitt (Brand Studio: aufklappbare Gruppe, Einrichtung: <details>)
  renderSection: (section: BrandIdentitySection, title: string, body: ReactNode) => ReactNode;
  // Brand Studio: zusätzlich «Aus Bibliothek» für einen Logo-/Briefpapier-Platz
  onPickFromLibrary?: (slot: LogoSlot | "letterhead" | "letterhead_follow") => void;
};

/** Felder der Fusszeile, die eingeschaltet sind (Standard: alle). */
export function footerFields(tokens: BrandTokens): FooterField[] {
  const value = tokens.layout?.header_footer?.footer_fields;
  return Array.isArray(value) ? (value as FooterField[]) : [...FOOTER_FIELDS];
}

/** Wert eines Fusszeilen-Felds (Organisationsangaben bzw. freier Text). */
export function footerValue(tokens: BrandTokens, field: FooterField): string {
  if (field === "text") return String(tokens.layout?.header_footer?.footer_text ?? "");
  return String((tokens.organization as Record<string, string | undefined> | undefined)?.[field] ?? "");
}

export function setFooterValue(tokens: BrandTokens, field: FooterField, value: string) {
  if (field === "text") tokens.layout.header_footer.footer_text = value;
  else (tokens.organization as Record<string, string>)[field] = value;
}

/** Feld der Fusszeile ein- oder ausschalten (Reihenfolge bleibt die feste der Fusszeile). */
export function toggleFooterField(tokens: BrandTokens, field: FooterField, on: boolean) {
  const current = new Set(footerFields(tokens));
  if (on) current.add(field);
  else current.delete(field);
  tokens.layout.header_footer.footer_fields = FOOTER_FIELDS.filter((item) => current.has(item));
}

const FOOTER_MAX: Record<FooterField, number> = { address: 600, phone: 60, email: 200, website: 300, iban: 60, uid: 120, text: 300 };

export function BrandIdentity({ tokens, onChange, assets, onAssetsChange, disabled = false, sections = BRAND_IDENTITY_SECTIONS, renderSection, onPickFromLibrary }: Props) {
  const t = useTranslations("documentStudio.identity");
  const toast = useToast();
  const [busy, setBusy] = useState<string | null>(null);
  const [license, setLicense] = useState(false);
  const [fontTarget, setFontTarget] = useState<"heading" | "body" | "both">("both");
  const ids = useId();
  const inputs = useRef<Record<string, HTMLInputElement | null>>({});
  const fonts = assets.filter((asset) => asset.kind === "font");
  const assetOf = (id: string | null | undefined) => (id ? assets.find((asset) => asset.id === id) ?? null : null);

  async function upload(slot: string, file: File, run: () => Promise<DocumentAsset[]>) {
    setBusy(slot);
    try {
      const created = await run();
      onAssetsChange([...created, ...assets.filter((asset) => !created.some((item) => item.id === asset.id))]);
      toast(t("uploaded", { name: file.name }), "success");
      return created;
    } catch (error) {
      toast(apiErrorMessage(error, t("uploadFailed")), "error");
      return [];
    } finally {
      setBusy(null);
    }
  }

  async function uploadLogo(slot: LogoSlot, file: File) {
    const [asset] = await upload(slot, file, async () => [await studioApi.uploadAsset(file, "image", "logo")]);
    if (asset) onChange((next) => { next.assets[slot] = asset.id; });
  }

  async function uploadStationery(slot: "letterhead" | "letterhead_follow", file: File) {
    const isPdf = file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
    const created = await upload(slot, file, async () => {
      if (!isPdf) return [await studioApi.uploadAsset(file, "image", "letterhead")];
      if (slot === "letterhead_follow") {
        // Folgeseiten: Seite 2 eines zweiseitigen Briefpapiers, sonst Seite 1
        try {
          return [await studioApi.uploadAsset(file, "image", "letterhead", null, { pdfPage: 2 })];
        } catch {
          return [await studioApi.uploadAsset(file, "image", "letterhead", null, { pdfPage: 1 })];
        }
      }
      const first = await studioApi.uploadAsset(file, "image", "letterhead", null, { pdfPage: 1 });
      // Ein zweiseitiges PDF bringt die Folgeseiten gleich mit (sofern dort noch nichts steht)
      if (!tokens.assets.letterhead_follow) {
        try {
          return [first, await studioApi.uploadAsset(file, "image", "letterhead", null, { pdfPage: 2 })];
        } catch {
          return [first];
        }
      }
      return [first];
    });
    if (!created.length) return;
    onChange((next) => {
      next.assets[slot] = created[0].id;
      if (created[1]) next.assets.letterhead_follow = created[1].id;
      next.layout.stationery = { ...stationeryOf(next), enabled: true };
    });
  }

  async function uploadFont(file: File) {
    const [asset] = await upload("font", file, async () => [await studioApi.uploadAsset(file, "font", "font", null, { licenseConfirmed: true })]);
    if (!asset) return;
    onChange((next) => {
      const roles = fontTarget === "both" ? (["heading", "body"] as const) : [fontTarget];
      roles.forEach((role) => { next.typography[role] = { builtin: null, asset_ids: [asset.id] }; });
    });
    setLicense(false);
  }

  function fileButton(slot: string, accept: string, label: string, onFile: (file: File) => void, extraDisabled = false) {
    return (
      <>
        <input
          ref={(element) => { inputs.current[slot] = element; }}
          type="file"
          hidden
          accept={accept}
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (file) onFile(file);
          }}
        />
        <button type="button" className="button-secondary" disabled={disabled || extraDisabled || busy !== null} onClick={() => inputs.current[slot]?.click()}>
          {busy === slot ? t("uploading") : label}
        </button>
      </>
    );
  }

  function imageSlot(slot: LogoSlot | "letterhead" | "letterhead_follow", accept: string, onFile: (file: File) => void) {
    const asset = assetOf(tokens.assets?.[slot]);
    return (
      <div className={`brand-identity-slot brand-identity-slot-${slot}`}>
        <div className={slot === "logo_alt" ? "brand-identity-thumb brand-identity-thumb-dark" : "brand-identity-thumb"} aria-hidden="true">
          {/* eslint-disable-next-line @next/next/no-img-element -- Asset der eigenen Organisation */}
          {asset ? <img src={asset.content_url} alt="" /> : <span className="muted">{t("empty")}</span>}
        </div>
        <div className="brand-identity-slot-body">
          <span className="field-label">{t(`slot.${slot}.label`)}</span>
          <span className="field-help">{t(`slot.${slot}.help`)}</span>
          <div className="studio-inline-actions">
            {fileButton(slot, accept, asset ? t("replace") : t("upload"), onFile)}
            {onPickFromLibrary ? (
              <button type="button" className="button-ghost" disabled={disabled} onClick={() => onPickFromLibrary(slot)}>
                {t("fromLibrary")}
              </button>
            ) : null}
            {tokens.assets?.[slot] ? (
              <button type="button" className="button-ghost" disabled={disabled} aria-label={t("removeNamed", { name: t(`slot.${slot}.label`) })} onClick={() => onChange((next) => { next.assets[slot] = null; })}>
                {t("remove")}
              </button>
            ) : null}
          </div>
        </div>
      </div>
    );
  }

  function fontSelect(role: "heading" | "body") {
    const choice = tokens.typography?.[role] ?? { builtin: "inter", asset_ids: [] };
    const value = choice.asset_ids?.length ? `asset:${choice.asset_ids[0]}` : choice.builtin ?? "inter";
    const uploaded = choice.asset_ids?.length ? assetOf(choice.asset_ids[0]) : null;
    const family = uploaded?.font_family ?? builtinFont(choice.builtin ?? "inter")?.family ?? "Inter";
    return (
      <label className="field-stack">
        <span className="field-label">{t(`font.${role}`)}</span>
        <Select
          value={value}
          disabled={disabled}
          onChange={(event) => {
            const picked = event.target.value;
            onChange((next) => {
              next.typography[role] = picked.startsWith("asset:") ? { builtin: null, asset_ids: [picked.slice(6)] } : { builtin: picked, asset_ids: [] };
            });
          }}
        >
          {BUILTIN_FONTS.map((font) => (
            <option key={font.key} value={font.key}>{t(`font.builtin.${font.key}`)}</option>
          ))}
          {fonts.map((asset) => (
            <option key={asset.id} value={`asset:${asset.id}`}>{t("font.own", { name: asset.font_family ?? asset.name })}</option>
          ))}
        </Select>
        {/* Schriftprobe in der gewählten Schrift (dieselbe Datei wie im PDF; Familie ist ein Laufzeitwert) */}
        <span className={role === "heading" ? "brand-identity-font-sample brand-identity-font-sample-heading" : "brand-identity-font-sample"} style={{ fontFamily: `"${family}", sans-serif` }} aria-hidden="true">
          {t("font.sample", { name: family })}
        </span>
      </label>
    );
  }

  // Gewählte Schriften für die Schriftprobe laden (mitgelieferte über /api/document-studio/fonts)
  const fontFamilies = (["heading", "body"] as const).map((role) => {
    const choice = tokens.typography?.[role];
    const uploaded = choice?.asset_ids?.length ? assetOf(choice.asset_ids[0]) : null;
    return uploaded?.font_family ?? builtinFont(choice?.builtin ?? "inter")?.family ?? "Inter";
  });
  useEffect(() => {
    registerDocumentFonts(fontFamilies, assets);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- nur bei neuer Schriftwahl
  }, [fontFamilies.join("|"), assets.length]);

  const stationery = stationeryOf(tokens);
  const enabledFields = footerFields(tokens);
  const body: Record<BrandIdentitySection, () => ReactNode> = {
    logos: () => (
      <div className="brand-identity-grid">
        {LOGO_SLOTS.map((slot) => <div key={slot}>{imageSlot(slot, IMAGE_ACCEPT, (file) => void uploadLogo(slot, file))}</div>)}
        <p className="field-help">{t("logosHelp")}</p>
      </div>
    ),
    fonts: () => (
      <>
        <div className="studio-field-grid">
          {fontSelect("heading")}
          {fontSelect("body")}
        </div>
        <p className="field-help">{t("font.fallbackHelp")}</p>
        <fieldset className="studio-fieldset brand-identity-font-upload">
          <legend className="field-label">{t("font.uploadTitle")}</legend>
          <label className="studio-inline-check">
            <input type="checkbox" checked={license} disabled={disabled} onChange={(event) => setLicense(event.target.checked)} />
            <span>{t("font.license")}</span>
          </label>
          <div className="studio-inline-actions">
            <label className="field-stack">
              <span className="field-label" id={`${ids}-target`}>{t("font.target")}</span>
              <Select value={fontTarget} aria-labelledby={`${ids}-target`} disabled={disabled} onChange={(event) => setFontTarget(event.target.value as "heading" | "body" | "both")}>
                {(["both", "heading", "body"] as const).map((target) => (
                  <option key={target} value={target}>{t(`font.targetValue.${target}`)}</option>
                ))}
              </Select>
            </label>
            {fileButton("font", FONT_ACCEPT, t("font.upload"), (file) => void uploadFont(file), !license)}
          </div>
          <span className="field-help">{t("font.uploadHelp")}</span>
        </fieldset>
      </>
    ),
    footer: () => (
      <>
        <label className="studio-inline-check">
          <input
            type="checkbox"
            checked={tokens.layout?.header_footer?.footer_contact === true}
            disabled={disabled}
            onChange={(event) => onChange((next) => { next.layout.header_footer.footer_contact = event.target.checked; })}
          />
          <span>{t("footer.enabled")}</span>
        </label>
        <p className="field-help">{t("footer.help")}</p>
        <div className="brand-identity-footer">
          {FOOTER_FIELDS.map((field) => (
            <div key={field} className="brand-identity-footer-row">
              <label className="field-stack">
                <span className="field-label">{t(`footer.field.${field}`)}</span>
                {field === "address" ? (
                  <textarea rows={2} value={footerValue(tokens, field)} maxLength={FOOTER_MAX[field]} disabled={disabled} onChange={(event) => onChange((next) => setFooterValue(next, field, event.target.value))} />
                ) : (
                  <input
                    value={footerValue(tokens, field)}
                    maxLength={FOOTER_MAX[field]}
                    disabled={disabled}
                    inputMode={field === "phone" ? "tel" : field === "email" ? "email" : undefined}
                    onChange={(event) => onChange((next) => setFooterValue(next, field, event.target.value))}
                  />
                )}
              </label>
              <label className="studio-inline-check brand-identity-footer-toggle">
                <input type="checkbox" checked={enabledFields.includes(field)} disabled={disabled} onChange={(event) => onChange((next) => toggleFooterField(next, field, event.target.checked))} />
                <span>{t("footer.show", { field: t(`footer.field.${field}`) })}</span>
              </label>
            </div>
          ))}
        </div>
      </>
    ),
    stationery: () => (
      <>
        <label className="studio-inline-check">
          <input type="checkbox" checked={stationery.enabled} disabled={disabled} onChange={(event) => onChange((next) => { next.layout.stationery = { ...stationeryOf(next), enabled: event.target.checked }; })} />
          <span>{t("stationery.enabled")}</span>
        </label>
        <p className="field-help">{t("stationery.help")}</p>
        <div className="brand-identity-grid">
          {imageSlot("letterhead", STATIONERY_ACCEPT, (file) => void uploadStationery("letterhead", file))}
          {imageSlot("letterhead_follow", STATIONERY_ACCEPT, (file) => void uploadStationery("letterhead_follow", file))}
        </div>
        <fieldset className="studio-fieldset" disabled={disabled || !stationery.enabled}>
          <legend className="field-label">{t("stationery.margins")}</legend>
          <label className="studio-inline-check">
            <input
              type="checkbox"
              checked={stationery.margins !== null}
              onChange={(event) => onChange((next) => { next.layout.stationery = { ...stationeryOf(next), margins: event.target.checked ? { ...DEFAULT_STATIONERY_MARGINS } : null }; })}
            />
            <span>{t("stationery.ownMargins")}</span>
          </label>
          <div className="studio-field-grid">
            {stationery.margins
              ? MARGIN_SIDES.map((side) => (
                  <label key={side} className="field-stack">
                    <span className="field-label">{t(`stationery.margin.${side}`)}</span>
                    <span className="studio-number">
                      <input
                        type="number"
                        min={0}
                        max={120}
                        step={1}
                        value={stationery.margins![side]}
                        onChange={(event) => onChange((next) => {
                          const current = stationeryOf(next);
                          next.layout.stationery = { ...current, margins: { ...(current.margins ?? DEFAULT_STATIONERY_MARGINS), [side]: Number(event.target.value || 0) } };
                        })}
                      />
                      <span className="studio-number-suffix">{t("unitMm")}</span>
                    </span>
                  </label>
                ))
              : null}
            <label className="field-stack">
              <span className="field-label">{t("stationery.firstOffset")}</span>
              <span className="studio-number">
                <input
                  type="number"
                  min={0}
                  max={120}
                  step={1}
                  value={stationery.first_page_offset}
                  onChange={(event) => onChange((next) => { next.layout.stationery = { ...stationeryOf(next), first_page_offset: Math.min(120, Math.max(0, Number(event.target.value || 0))) }; })}
                />
                <span className="studio-number-suffix">{t("unitMm")}</span>
              </span>
            </label>
          </div>
          {(["hide_header", "hide_footer"] as const).map((key) => (
            <label key={key} className="studio-inline-check">
              <input type="checkbox" checked={stationery[key]} onChange={(event) => onChange((next) => { next.layout.stationery = { ...stationeryOf(next), [key]: event.target.checked }; })} />
              <span>{t(`stationery.${key}`)}</span>
            </label>
          ))}
        </fieldset>
      </>
    ),
  };

  return <>{sections.map((section) => <div key={section}>{renderSection(section, t(`section.${section}`), body[section]())}</div>)}</>;
}

/** Fehlende Teile (ältere oder unvollständige Tokens) mit Standardwerten auffüllen, damit die
 * Abschnitte schreiben können; das Backend ergänzt dieselben Standardwerte. */
export function withIdentityDefaults(tokens: BrandTokens): BrandTokens {
  const next = structuredClone(tokens);
  // Teil-Tokens (z. B. aus Tests oder älteren Antworten): fehlende Felder als leer behandeln
  const partial = next as Partial<BrandTokens>;
  const assetDefaults: BrandTokens["assets"] = { logo: null, logo_alt: null, letterhead: null, background: null, watermark: null, footer_image: null, images: [] };
  const organizationDefaults: BrandTokens["organization"] = { name: "", address: "", contact: "", website: "", place: "" };
  next.assets = Object.assign(assetDefaults, partial.assets ?? {});
  next.organization = Object.assign(organizationDefaults, partial.organization ?? {});
  next.layout = { ...(next.layout ?? ({} as BrandTokens["layout"])) };
  next.layout.header_footer = { ...(next.layout.header_footer ?? {}) };
  next.layout.stationery = stationeryOf(next);
  return next;
}

/** Briefpapier-Einstellungen mit Standardwerten (ältere Profile kennen sie noch nicht). */
export function stationeryOf(tokens: BrandTokens): NonNullable<BrandTokens["layout"]["stationery"]> {
  return { enabled: false, margins: null, first_page_offset: 0, hide_header: false, hide_footer: false, ...(tokens.layout?.stationery ?? {}) };
}
