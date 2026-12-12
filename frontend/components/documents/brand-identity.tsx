"use client";

// Erscheinungsbild-Bausteine, die Einrichtung (Schritt «Erscheinungsbild») und Brand Studio
// gemeinsam nutzen (1.13): Logos (Haupt, dunkler Hintergrund, Signet), Schriften (mitgelieferte
// oder eigene Datei mit Lizenzbestätigung), A4-Fusszeile (Felder je ein/aus) und Briefpapier
// (Bild oder PDF für Seite 1 und Folgeseiten, Satzspiegel). Alles schreibt nur in die Tokens des
// Brand-Profils (``onChange``); gespeichert wird vom Aufrufer. Uploads gehen über die normale
// Asset-Pipeline (Magic Bytes, Virenscan, Grenzen; PDF/WOFF werden im Render-Worker verarbeitet).
// Seit 1.15 kommen die Angaben der A4-Fusszeile aus den Stammdaten der Organisation (Einstellungen ›
// Organisation › Profil, «Kontakt- und Rechnungsangaben»); hier nur anzeigen/ausblenden und je
// Angabe bewusst übersteuern (leer = folgt der Organisation). Hauptlogo und Signet folgen ohne
// eigenes Bild dem Logo der Organisation.

import Link from "next/link";
import type { Route } from "next";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useLocale, useTranslations } from "next-intl";

import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { registerDocumentFonts } from "@/components/documents/designer/brand-preview";
import { apiErrorMessage, studioApi, type DocumentAsset } from "@/lib/documents/api";
import { BUILTIN_FONTS, builtinFont } from "@/lib/documents/builtin-fonts";
import type { BrandTokens } from "@/lib/documents/layout";
import { useLogoPaletteSource } from "@/lib/color/use-image-palette";
import {
  ADDRESS_PARTS,
  addressLines,
  bankLine,
  COUNTRY_CHOICES,
  countryName,
  ORGANIZATION_DETAILS_MAX,
  useOrganizationDetailsValue,
  type AddressPart,
  type AddressValues,
  type OrganizationDetails,
} from "@/lib/organization-details";

/** Organisationsangaben bzw. Logo bearbeiten (Einstellungen › Organisation › Profil) */
const ORGANIZATION_DETAILS_HREF = "/tenant-settings#kontakt";
const ORGANIZATION_LOGO_HREF = "/tenant-settings#stammdaten";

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

/** Eigener Wert des Profils für ein Fusszeilen-Feld (leer = folgt der Organisation). Adresse:
 *  Teile bzw. Freitext vor 1.15 als eine Zeile. */
export function footerValue(tokens: BrandTokens, field: FooterField): string {
  if (field === "text") return String(tokens.layout?.header_footer?.footer_text ?? "");
  if (field === "address") {
    const own = addressOverride(tokens);
    return own ? addressLines(own).join(", ") : "";
  }
  return String((tokens.organization as Record<string, string | undefined> | undefined)?.[field] ?? "");
}

export function setFooterValue(tokens: BrandTokens, field: Exclude<FooterField, "address">, value: string) {
  if (field === "text") tokens.layout.header_footer.footer_text = value;
  else (tokens.organization as Record<string, string>)[field] = value;
}

/** Übersteuerte Adresse des Profils (Teile; ein Freitext vor 1.15 steht im Adresszusatz), sonst null. */
export function addressOverride(tokens: BrandTokens): AddressValues | null {
  const org = (tokens.organization ?? {}) as Record<string, string | undefined>;
  const parts = Object.fromEntries(ADDRESS_PARTS.map((part) => [part, org[part] ?? ""])) as AddressValues;
  if (ADDRESS_PARTS.some((part) => part !== "country" && parts[part].trim())) return parts;
  const legacy = (org.address ?? "").split(/\r?\n/).map((line) => line.trim()).filter(Boolean).join(", ");
  return legacy ? { street: "", house_number: "", address_extra: legacy, postal_code: "", city: "", country: "" } : null;
}

export function setAddressOverride(tokens: BrandTokens, values: AddressValues | null) {
  const org = tokens.organization as Record<string, string>;
  for (const part of ADDRESS_PARTS) org[part] = values?.[part] ?? "";
  org.address = "";
}

/** Wert, den die Fusszeile zeigt: eigener Wert des Profils, sonst Organisation (null = unbekannt). */
export function effectiveFooterValue(tokens: BrandTokens, field: FooterField, details: OrganizationDetails | null): string {
  const own = footerValue(tokens, field).trim();
  if (own || !details) return own;
  if (field === "address") return addressLines(details).join(", ");
  if (field === "iban") return bankLine(details);
  if (field === "text") return details.footer_note.trim();
  return details[field].trim();
}

/** Feld der Fusszeile ein- oder ausschalten (Reihenfolge bleibt die feste der Fusszeile). */
export function toggleFooterField(tokens: BrandTokens, field: FooterField, on: boolean) {
  const current = new Set(footerFields(tokens));
  if (on) current.add(field);
  else current.delete(field);
  tokens.layout.header_footer.footer_fields = FOOTER_FIELDS.filter((item) => current.has(item));
}

const FOOTER_MAX: Record<Exclude<FooterField, "address">, number> = { phone: 60, email: 200, website: 300, iban: 200, uid: 120, text: 300 };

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
  const locale = useLocale();
  // Stammdaten der Organisation für die Fusszeile (nur mit settings.manage lesbar, sonst null)
  const details = useOrganizationDetailsValue(sections.includes("footer"));
  // Angaben, die gerade übersteuert werden (auch solange das eigene Feld noch leer ist)
  const [editing, setEditing] = useState<Set<FooterField>>(() => new Set());
  // Logo der Organisation: Bibliothekseintrag (1.15, folgt dem Profil) bzw. Logo der App-Shell
  const shellLogo = useLogoPaletteSource();
  const tenantLogoUrl = assets.find((asset) => asset.tenant_logo)?.content_url ?? shellLogo;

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
    // Hauptlogo und Signet folgen ohne eigenes Bild dem Logo der Organisation (1.15)
    const followsOrganization = slot === "logo" || slot === "logo_mark";
    const organizationLogo = followsOrganization && !tokens.assets?.[slot] ? tenantLogoUrl : null;
    const thumb = asset?.content_url ?? organizationLogo;
    return (
      <div className={`brand-identity-slot brand-identity-slot-${slot}`}>
        <div className={slot === "logo_alt" ? "brand-identity-thumb brand-identity-thumb-dark" : "brand-identity-thumb"} aria-hidden="true">
          {/* eslint-disable-next-line @next/next/no-img-element -- Asset bzw. Logo der eigenen Organisation */}
          {thumb ? <img src={thumb} alt="" /> : <span className="muted">{t("empty")}</span>}
        </div>
        <div className="brand-identity-slot-body">
          <span className="field-label">{t(`slot.${slot}.label`)}</span>
          <span className="field-help">{t(`slot.${slot}.help`)}</span>
          {organizationLogo ? (
            <span className="brand-identity-source">
              <span className="muted">{t("logoFromOrganization")}</span>
              <Link href={ORGANIZATION_LOGO_HREF as Route}>{t("editOrganizationLogo")}</Link>
            </span>
          ) : null}
          <div className="studio-inline-actions">
            {fileButton(slot, accept, asset ? t("replace") : t("upload"), onFile)}
            {onPickFromLibrary ? (
              <button type="button" className="button-ghost" disabled={disabled} onClick={() => onPickFromLibrary(slot)}>
                {t("fromLibrary")}
              </button>
            ) : null}
            {tokens.assets?.[slot] ? (
              followsOrganization && tenantLogoUrl ? (
                <button type="button" className="button-ghost" disabled={disabled} aria-label={t("useOrganizationLogoNamed", { name: t(`slot.${slot}.label`) })} onClick={() => onChange((next) => { next.assets[slot] = null; })}>
                  {t("useOrganizationLogo")}
                </button>
              ) : (
                <button type="button" className="button-ghost" disabled={disabled} aria-label={t("removeNamed", { name: t(`slot.${slot}.label`) })} onClick={() => onChange((next) => { next.assets[slot] = null; })}>
                  {t("remove")}
                </button>
              )
            ) : null}
          </div>
        </div>
      </div>
    );
  }

  /** Eingabe für eine übersteuerte Angabe; die Adresse in Teilen wie in den Organisationsangaben. */
  function footerEditor(field: FooterField) {
    const labelledBy = `${ids}-footer-${field}`;
    if (field !== "address") {
      return (
        <input
          aria-labelledby={labelledBy}
          value={footerValue(tokens, field)}
          maxLength={FOOTER_MAX[field]}
          disabled={disabled}
          inputMode={field === "phone" ? "tel" : field === "email" ? "email" : undefined}
          onChange={(event) => onChange((next) => setFooterValue(next, field, event.target.value))}
        />
      );
    }
    const values = addressOverride(tokens) ?? { street: "", house_number: "", address_extra: "", postal_code: "", city: "", country: "" };
    const setPart = (part: AddressPart, value: string) => onChange((next) => setAddressOverride(next, { ...(addressOverride(next) ?? values), [part]: value }));
    const countries = Array.from(new Set<string>([...COUNTRY_CHOICES, values.country || "CH"]));
    return (
      <div className="brand-footer-address" role="group" aria-labelledby={labelledBy}>
        {(["street", "house_number", "address_extra", "postal_code", "city"] as const).map((part) => (
          <label key={part} className={`field-stack brand-footer-address-${part}`}>
            <span className="field-help">{t(`footer.part.${part}`)}</span>
            <input value={values[part]} maxLength={ORGANIZATION_DETAILS_MAX[part]} disabled={disabled} onChange={(event) => setPart(part, event.target.value)} />
          </label>
        ))}
        <label className="field-stack brand-footer-address-country">
          <span className="field-help">{t("footer.part.country")}</span>
          <Select value={values.country || "CH"} disabled={disabled} onChange={(event) => setPart("country", event.target.value)}>
            {countries.map((code) => (
              <option key={code} value={code}>{countryName(code, locale)}</option>
            ))}
          </Select>
        </label>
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
        <Switch
          checked={tokens.layout?.header_footer?.footer_contact === true}
          disabled={disabled}
          label={t("footer.enabled")}
          help={t("footer.help")}
          onChange={(checked) => onChange((next) => { next.layout.header_footer.footer_contact = checked; })}
        />
        <div className="brand-footer-format">
          <span className="field-label" id={`${ids}-format`}>{t("footer.format")}</span>
          <SegmentedControl
            aria-labelledby={`${ids}-format`}
            value={tokens.layout?.header_footer?.footer_address_format === "multi" ? "multi" : "single"}
            options={(["single", "multi"] as const).map((value) => ({ value, label: t(`footer.formatValue.${value}`), disabled }))}
            onChange={(value) => onChange((next) => { next.layout.header_footer.footer_address_format = value; })}
          />
        </div>
        <p className="field-help brand-identity-source">
          <span>{t("footer.fromOrganizationHelp")}</span>
          <Link href={ORGANIZATION_DETAILS_HREF as Route}>{t("footer.editOrganization")}</Link>
        </p>
        <ul className="brand-footer-list">
          {FOOTER_FIELDS.map((field) => {
            const label = t(`footer.field.${field}`);
            const own = field === "address" ? addressOverride(tokens) !== null : footerValue(tokens, field).trim() !== "";
            const overridden = own || editing.has(field);
            const shown = effectiveFooterValue(tokens, field, details);
            return (
              <li key={field} className="brand-footer-item">
                <div className="brand-footer-item-main">
                  <span className="field-label" id={`${ids}-footer-${field}`}>{label}</span>
                  {overridden ? (
                    footerEditor(field)
                  ) : (
                    <span className={shown ? "brand-footer-value" : "brand-footer-value muted"}>{shown || (details ? t("footer.notSet") : t("footer.fromOrganization"))}</span>
                  )}
                  <span className="brand-footer-badge muted">{overridden ? t("footer.overridden") : t("footer.fromOrganization")}</span>
                </div>
                <div className="brand-footer-item-actions">
                  <button
                    type="button"
                    className="button-ghost"
                    disabled={disabled}
                    aria-label={overridden ? t("footer.followNamed", { field: label }) : t("footer.overrideNamed", { field: label })}
                    onClick={() => {
                      if (overridden) {
                        onChange((next) => (field === "address" ? setAddressOverride(next, null) : setFooterValue(next, field, "")));
                        setEditing((current) => { const updated = new Set(current); updated.delete(field); return updated; });
                      } else {
                        // Mit dem Wert der Organisation vorbelegen, damit nur das Abweichende getippt wird
                        if (details) {
                          onChange((next) => {
                            if (field === "address") setAddressOverride(next, Object.fromEntries(ADDRESS_PARTS.map((part) => [part, details[part]])) as AddressValues);
                            else setFooterValue(next, field, field === "iban" ? bankLine(details) : field === "text" ? details.footer_note : details[field]);
                          });
                        }
                        setEditing((current) => new Set(current).add(field));
                      }
                    }}
                  >
                    {overridden ? t("footer.follow") : t("footer.override")}
                  </button>
                  <Switch
                    className="brand-footer-switch"
                    checked={enabledFields.includes(field)}
                    disabled={disabled}
                    label={t("footer.visible")}
                    ariaLabel={t("footer.show", { field: label })}
                    onChange={(checked) => onChange((next) => toggleFooterField(next, field, checked))}
                  />
                </div>
              </li>
            );
          })}
        </ul>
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
  const organizationDefaults: BrandTokens["organization"] = { name: "", address: "", contact: "", website: "", place: "", street: "", house_number: "", address_extra: "", postal_code: "", city: "", country: "" };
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
