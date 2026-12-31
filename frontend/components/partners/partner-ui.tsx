"use client";

import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { ApiError } from "@/lib/api/client";
import { formatMoney } from "@/lib/utils/format";

import type { PartnerKind, PartnerRole, PartnerSource } from "./partner-types";

/** Bekannte Fehlercodes des Backends mit eigener Meldung (partners.errors.<code>). */
const KNOWN_CODES = new Set([
  "partner_name_required", "partner_iban_invalid", "partner_iban_needs_creditor", "partner_email_invalid",
  "partner_country_invalid", "partner_too_long", "partner_invalid_characters", "partner_conflict",
  "partner_payer_links_active", "partner_contact_details_required", "partner_anonymized", "partner_referenced",
  "partner_member_exists", "partner_member_not_found", "partner_member_has_no_own_data", "partner_db_conflict",
  "contact_details_mfa_required", "payer_already_assigned", "payer_other_assigned", "payer_partner_inactive", "payer_self",
  "payer_conflict", "payer_replace_future", "payer_not_suggested", "payer_not_confirmed", "payer_member_not_found",
  "payer_db_conflict", "until_past", "partner_member_use_person_export",
  "partner_phone_invalid", "partner_contacts_only_organization", "partner_contact_anonymized", "partner_archived",
  "partner_note_required", "partner_unknown_field",
]);

function errorCode(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const detail = error.detail as { code?: unknown } | undefined;
  return typeof detail?.code === "string" ? detail.code : null;
}

/** Übersetzte Meldung zu einem Fehler aus dem Backend; unbekannte Fehler mit der allgemeinen Meldung. */
export function usePartnerError() {
  const t = useTranslations("partners");
  return (error: unknown): string => {
    const code = errorCode(error);
    if (code && KNOWN_CODES.has(code)) return t(`errors.${code}`);
    return t("errors.generic");
  };
}

export function partnerErrorCode(error: unknown): string | null {
  return errorCode(error);
}

export function useMoney() {
  const locale = useLocale();
  return (rappen: number | null | undefined, currency: string) =>
    rappen == null ? "–" : formatMoney(rappen / 100, currency, locale, { currencyFirst: true });
}

/** Rollen als Badges: Debitor und Kunde blau (in Rechnungen bzw. am Projekt wählbar), Kreditor und
 * Lieferant neutral (Mockup Nr. 51). */
export function RoleBadges({ roles }: { roles: PartnerRole[] }) {
  const t = useTranslations("partners");
  if (!roles.length) return <span className="muted">{t("roles.none")}</span>;
  return (
    <span className="partner-badges">
      {roles.map((role) => (
        <Badge key={role} variant={role === "customer" || role === "debtor" ? "info" : "neutral"}>{t(`roles.${role}`)}</Badge>
      ))}
    </span>
  );
}

/** Herkunft als neutrales Badge; von Hand Gepflegtes ohne Badge, nur als Text (Mockups Nr. 51 und 95). */
export function SourceBadge({ source }: { source: PartnerSource }) {
  const t = useTranslations("partners");
  if (source === "manual") return null;
  return <Badge variant="neutral">{t(`source.${source}`)}</Badge>;
}

/** Zelle «Herkunft» der Liste: «von Hand» als Text, sonst das Badge. */
export function SourceCell({ source }: { source: PartnerSource }) {
  const t = useTranslations("partners");
  if (source === "manual") return <span className="muted">{t("sourceCell.manual")}</span>;
  return <SourceBadge source={source} />;
}

/** Symbol Person / Firma mit Textalternative. */
export function KindIcon({ kind }: { kind: PartnerKind }) {
  const t = useTranslations("partners");
  return (
    <span className="partner-kind" title={t(`kind.${kind}`)}>
      <svg width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
        {kind === "person" ? (
          <><circle cx="12" cy="8" r="3.5" /><path d="M5 20c.8-3.6 3.6-5.5 7-5.5s6.2 1.9 7 5.5" /></>
        ) : (
          <><rect x="4" y="3.5" width="11" height="17" rx="1.5" /><path d="M15 9h4.5v11.5H15M7.5 7.5h4M7.5 11h4M7.5 14.5h4M9 20.5v-3" /></>
        )}
      </svg>
      <span className="visually-hidden">{t(`kind.${kind}`)}</span>
    </span>
  );
}

/** «Adresse vorhanden ✓» mit Schloss (geschützte Privatadresse, gleich in allen Ansichten). */
export function ProtectedAddress() {
  const t = useTranslations("partners");
  return (
    <span className="partner-protected" title={t("protected.hint")}>
      <svg width={13} height={13} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
        <rect x="5" y="11" width="14" height="9" rx="2" /><path d="M8 11V8a4 4 0 018 0v3" />
      </svg>
      {t("protected.present")}
    </span>
  );
}

/** Ort einer Privatperson in der Liste: «geschützt» mit Schloss (Mockup Nr. 51). */
export function ListProtectedPlace() {
  const t = useTranslations("partners");
  return (
    <span className="partner-protected" title={t("protected.hint")}>
      <LockIcon />
      {t("protected.listShort")}
    </span>
  );
}

function LockIcon() {
  return (
    <svg width={13} height={13} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <rect x="5" y="11" width="14" height="9" rx="2" /><path d="M8 11V8a4 4 0 018 0v3" />
    </svg>
  );
}

/** Karte der Partner-Detailseite: gleicher Aufbau wie die Karten der Personenseite (Klassen pp-* aus
 * person.css, im Layout von /partners geladen), damit beide Detailseiten gleich aussehen. */
export function PartnerCard({ id, icon, title, actions, editing, children, testId }: {
  id: string;
  icon: React.ReactNode;
  title: string;
  actions?: React.ReactNode;
  editing?: boolean;
  children: React.ReactNode;
  testId?: string;
}) {
  return (
    <section id={id} className={`card section-card pp-card${editing ? " pp-card-editing" : ""}`} aria-labelledby={`${id}-title`} data-testid={testId}>
      <header className="pp-card-head">
        <span className="pp-card-icon">{icon}</span>
        <h2 id={`${id}-title`} className="pp-card-title">{title}</h2>
        {actions ? <span className="pp-card-actions">{actions}</span> : null}
      </header>
      {children}
    </section>
  );
}
