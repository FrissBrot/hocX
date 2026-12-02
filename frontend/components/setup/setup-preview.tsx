"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { TotpQrCode } from "@/components/security/totp-qr-code";
import type { SetupStepKey, TenantSummary } from "@/types/api";

/**
 * Vorschau «So sieht es aus» neben einem Assistenten-Schritt (Design «hocX Einrichtung»):
 * - sidebar: Seitenleiste mit Logo/Name und Kopf der Einladungs-E-Mail
 * - letter: erste Seite eines Protokoll-PDFs in Farbe, Schrift und Aufbau des Erscheinungsbilds
 * - phone: Termine und Pendenzen in der Kalender-App
 * - qr: QR-Code, der diesen Schritt auf dem Handy öffnet (/setup?step=<key>, ohne Token: dort
 *   meldet man sich normal an bzw. ist schon angemeldet)
 * Reine Anzeige (aria-hidden bis auf den QR-Code und die Überschrift), keine Bedienelemente.
 */
export type SetupPreviewKind = "sidebar" | "letter" | "phone" | "qr";
export type SetupLetterStyle = { color: string; font: SetupLetterFont; layout: SetupLetterLayout; title?: string };
export type SetupLetterFont = "liberation_serif" | "inter" | "liberation_sans";
export type SetupLetterLayout = "classic" | "modern" | "compact";

/** Absolute Adresse des Schritts für den QR-Code (Origin der aktuellen Seite, ohne Token). */
export function setupStepUrl(origin: string, step: SetupStepKey): string {
  return `${origin.replace(/\/+$/, "")}/setup?step=${encodeURIComponent(step)}`;
}

function OrgMark({ tenant, color }: { tenant: TenantSummary; color?: string }) {
  if (tenant.profile_image_url) {
    // eslint-disable-next-line @next/next/no-img-element -- Logo aus der API (signierte URL)
    return <img className="setup-pv-logo" src={tenant.profile_image_url} alt="" />;
  }
  return (
    <span className="setup-pv-logo setup-pv-logo-empty" style={color ? { background: color } : undefined}>
      {tenant.name.slice(0, 1).toUpperCase()}
    </span>
  );
}

export function SetupPreview({
  kind,
  tenant,
  step,
  letter,
}: {
  kind: SetupPreviewKind;
  tenant: TenantSummary;
  step: SetupStepKey;
  letter?: SetupLetterStyle;
}) {
  const t = useTranslations("setup.preview");
  return (
    <aside className={`setup-preview setup-preview-${kind}`} aria-label={t("label")}>
      <span className="setup-preview-label">{kind === "letter" ? t("letterLabel") : kind === "qr" ? t("qrTitle") : t("label")}</span>
      {kind === "sidebar" ? <SidebarPreview tenant={tenant} /> : null}
      {kind === "letter" ? <LetterPreview tenant={tenant} style={letter ?? { color: "", font: "inter", layout: "classic" }} /> : null}
      {kind === "phone" ? <PhonePreview /> : null}
      {kind === "qr" ? <QrPreview step={step} /> : null}
    </aside>
  );
}

function SidebarPreview({ tenant }: { tenant: TenantSummary }) {
  const t = useTranslations("setup.preview");
  return (
    <div className="setup-pv-stack" aria-hidden="true">
      <div className="setup-pv-card setup-pv-sidebar">
        <OrgMark tenant={tenant} />
        <span className="setup-pv-text">
          <strong>{tenant.name}</strong>
          <span className="muted">{t("sidebar")}</span>
        </span>
      </div>
      <div className="setup-pv-card setup-pv-mail">
        <span className="setup-pv-mail-head">
          <OrgMark tenant={tenant} />
          <strong>{tenant.name}</strong>
        </span>
        <span>{t("invitationText")}</span>
        <span className="muted setup-pv-caption">{t("invitation")}</span>
      </div>
    </div>
  );
}

function LetterPreview({ tenant, style }: { tenant: TenantSummary; style: SetupLetterStyle }) {
  const t = useTranslations("setup.preview");
  // Brand-Farbe ist Dokumentfarbe (Daten), daher als Laufzeitwert; ohne Wahl die Akzentfarbe
  const accent = style.color ? { color: style.color } : undefined;
  const bar = style.color ? { background: style.color } : undefined;
  return (
    <div className={`setup-pv-letter setup-pv-letter-${style.layout} setup-pv-font-${style.font}`} aria-hidden="true">
      <span className="setup-pv-letter-head">
        {style.layout === "modern" ? <span className="setup-pv-letter-band" style={bar} /> : null}
        <span className="setup-pv-letter-org">
          <OrgMark tenant={tenant} color={style.color || undefined} />
          <strong style={accent}>{tenant.name}</strong>
        </span>
        <span className="muted">{t("letterNumber")}</span>
      </span>
      {style.layout === "classic" ? <span className="setup-pv-letter-rule" style={bar} /> : null}
      <strong className="setup-pv-letter-title" style={accent}>
        {style.title ?? t("letterTitle")}
      </strong>
      <span className="setup-pv-line" />
      <span className="setup-pv-line" />
      <span className="setup-pv-line setup-pv-line-short" />
      <span className="setup-pv-letter-section" style={accent}>
        {t("letterSection")}
      </span>
      <span className="setup-pv-line" />
      <span className="setup-pv-line setup-pv-line-short" />
      <span className="muted setup-pv-letter-foot">{t("letterFooter", { tenant: tenant.name })}</span>
    </div>
  );
}

function PhonePreview() {
  const t = useTranslations("setup.preview");
  const rows = ["event1", "event2", "todo"] as const;
  return (
    <div className="setup-pv-stack" aria-hidden="true">
      <div className="setup-pv-phone">
        <span className="setup-pv-phone-title">{t("phoneTitle")}</span>
        {rows.map((row) => (
          <span key={row} className={`setup-pv-phone-row setup-pv-phone-row-${row}`}>
            <span className="setup-pv-phone-dot" />
            <span className="setup-pv-text">
              <strong>{t(`phone.${row}.title`)}</strong>
              <span className="muted">{t(`phone.${row}.meta`)}</span>
            </span>
          </span>
        ))}
      </div>
      <span className="muted setup-pv-caption">{t("phoneNote")}</span>
    </div>
  );
}

function QrPreview({ step }: { step: SetupStepKey }) {
  const t = useTranslations("setup.preview");
  // Erst im Browser: der Origin (eigene Domain des Vereins oder Standardadresse) gilt nur dort
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    setUrl(setupStepUrl(window.location.origin, step));
  }, [step]);
  return (
    <div className="setup-pv-qr">
      {url ? <TotpQrCode value={url} size={132} alt={t("qrAlt")} /> : <span className="setup-pv-qr-empty" aria-hidden="true" />}
      <span className="muted setup-pv-caption">{t("qrText")}</span>
    </div>
  );
}
