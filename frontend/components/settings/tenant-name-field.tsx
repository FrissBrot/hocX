"use client";

import { useId } from "react";
import { useTranslations } from "next-intl";

import { WEBSITE_CONTACT_FALLBACK } from "@/lib/contact";
import { Badge } from "@/components/ui/badge";
import { LockedField } from "@/components/ui/locked-field";

type Props = {
  value: string;
  onChange: (value: string) => void;
  /** Name durch hocX verifiziert: nur lesend, ändern nur über den Support (1.12, Backend 409). */
  verified: boolean;
  /** Kontaktadresse des Supports (WEBSITE_CONTACT_EMAIL der Seite), sonst die Betreiberadresse. */
  supportEmail?: string | null;
  /** Verifiziert als Text (Name, Abzeichen, Support-Link) statt gesperrtem Feld (Profil 1.14) */
  verifiedAsText?: boolean;
  /** Aufbau Mobile: Feld ohne field-stack-Hülle des Desktop-Formulars */
  className?: string;
  /** Sprungmarke der Einstellungssuche (lib/search/setting-entries.ts) */
  searchAnchor?: string;
};

/**
 * Name der Organisation (Einstellungen › Profil, Mobile, Einrichtungs-Assistent). Ist der Name
 * verifiziert, ist das Feld gesperrt (LockedField: nicht fokussierbar, Name und Hinweis für
 * Screenreader über die Gruppe) und zeigt «Von hocX verifiziert» mit dem Weg zum Support.
 */
export function TenantNameField({ value, onChange, verified, verifiedAsText, supportEmail, className, searchAnchor }: Props) {
  const t = useTranslations("tenantSettings");
  const inputId = useId();
  const hintId = `${inputId}-hint`;
  const email = supportEmail?.trim() || WEBSITE_CONTACT_FALLBACK;
  const mailto = `mailto:${email}?subject=${encodeURIComponent(t("profile.verifiedNameSupportSubject", { name: value }))}`;
  return (
    <div className={className ? `field-stack ${className}` : "field-stack"} data-search-anchor={searchAnchor}>
      {verified && verifiedAsText ? (
        <div className="tenant-name-text" role="group" aria-labelledby={`${inputId}-label`} aria-describedby={hintId} data-testid="tenant-name-text">
          <span className="field-label" id={`${inputId}-label`}>{t("tenantNameLabel")}</span>
          <span className="tenant-name-text-value">
            <strong>{value}</strong>
            <Badge variant="success" dot>{t("profile.verifiedBadge")}</Badge>
          </span>
        </div>
      ) : verified ? (
        // Verifiziert (1.13.1): gesperrtes Feld statt readOnly-Input, nicht anklickbar/fokussierbar;
        // Screenreader lesen Name + «gesperrt» + den Hinweis mit dem Weg zum Support
        <LockedField label={t("tenantNameLabel")} value={value} reasonId={hintId} testId="tenant-name-locked" />
      ) : (
        <>
          <label className="field-label" htmlFor={inputId}>{t("tenantNameLabel")}</label>
          <input
            id={inputId}
            value={value}
            onChange={(event) => onChange(event.target.value)}
            autoComplete="organization"
            required
          />
        </>
      )}
      {verified ? (
        <span className="field-help tenant-verified-name" id={hintId}>
          {verifiedAsText ? null : <Badge variant="success" dot>{t("profile.verifiedBadge")}</Badge>}
          <span>{t("profile.verifiedNameHint")}</span>
          <a href={mailto} className="tenant-verified-name-support">{t("profile.verifiedNameSupport")}</a>
        </span>
      ) : null}
    </div>
  );
}
