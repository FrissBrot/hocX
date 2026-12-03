"use client";

import { useId } from "react";
import { useTranslations } from "next-intl";

import { WEBSITE_CONTACT_FALLBACK } from "@/lib/contact";
import { Badge } from "@/components/ui/badge";

type Props = {
  value: string;
  onChange: (value: string) => void;
  /** Name durch hocX verifiziert: nur lesend, ändern nur über den Support (1.12, Backend 409). */
  verified: boolean;
  /** Kontaktadresse des Supports (WEBSITE_CONTACT_EMAIL der Seite), sonst die Betreiberadresse. */
  supportEmail?: string | null;
  /** Aufbau Mobile: Feld ohne field-stack-Hülle des Desktop-Formulars */
  className?: string;
};

/**
 * Name der Organisation (Einstellungen › Profil, Mobile, Einrichtungs-Assistent). Ist der Name
 * verifiziert, ist das Feld schreibgeschützt (bleibt im Tab-Fluss, damit Screenreader den Namen
 * und den Hinweis vorlesen) und zeigt «Von hocX verifiziert» mit dem Weg zum Support.
 */
export function TenantNameField({ value, onChange, verified, supportEmail, className }: Props) {
  const t = useTranslations("tenantSettings");
  const inputId = useId();
  const hintId = `${inputId}-hint`;
  const email = supportEmail?.trim() || WEBSITE_CONTACT_FALLBACK;
  const mailto = `mailto:${email}?subject=${encodeURIComponent(t("profile.verifiedNameSupportSubject", { name: value }))}`;
  return (
    <div className={className ? `field-stack ${className}` : "field-stack"}>
      <label className="field-label" htmlFor={inputId}>{t("tenantNameLabel")}</label>
      <input
        id={inputId}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        readOnly={verified}
        aria-describedby={verified ? hintId : undefined}
        autoComplete="organization"
        required
      />
      {verified ? (
        <span className="field-help tenant-verified-name" id={hintId}>
          <Badge variant="success" dot>{t("profile.verifiedBadge")}</Badge>
          <span>{t("profile.verifiedNameHint")}</span>
          <a href={mailto} className="tenant-verified-name-support">{t("profile.verifiedNameSupport")}</a>
        </span>
      ) : null}
    </div>
  );
}
