"use client";

import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import type { ExternalOwnership } from "@/types/api";
import { hitobitoSourceName } from "@/lib/integrations/hitobito-source";

/** Felder, die hitobito bei einer verknüpften Person führt (Backend ownership.MANAGED_FIELDS). */
export const HITOBITO_MANAGED_FIELDS = ["first_name", "last_name", "display_name", "email", "joined_at", "left_at"] as const;
export type HitobitoManagedField = (typeof HITOBITO_MANAGED_FIELDS)[number];

/** Kontaktfelder, die eine hitobito-Verbindung je nach Einstellung führt (P6, 1.18). Welche davon
 *  tatsächlich gesperrt sind, sagt das Backend je Person über ``external_managed_fields``. */
export const HITOBITO_MANAGED_CONTACT_FIELDS = ["nickname", "phone_mobile", "phone_other", "address_extra", "street", "zip", "town", "country", "birthdate"] as const;

/** Führt die Verbindung bei dieser Person mindestens ein Kontaktfeld (P6)? Nur Benutzerführung -
 *  das Backend lehnt Änderungen ohnehin mit 409 «hitobito_managed» ab. */
export function hitobitoManagedContact(person: ExternalOwnership | null | undefined): boolean {
  const managed = person?.external_managed_fields ?? [];
  return HITOBITO_MANAGED_CONTACT_FIELDS.some((field) => managed.includes(field));
}

/** Ist dieses Feld bei der Person von hitobito geführt (in hocX nur lesend)? Nur Benutzerführung -
 * das Backend lehnt Änderungen ohnehin mit 409 «hitobito_managed» ab. */
export function isHitobitoManaged(person: ExternalOwnership | null | undefined, field: HitobitoManagedField): boolean {
  return Boolean(person?.external_managed_fields?.includes(field));
}

export function hitobitoManaged(person: ExternalOwnership | null | undefined): boolean {
  return Boolean(person?.external_managed_fields?.length);
}

type Props = {
  person: ExternalOwnership;
  /** id für aria-describedby der gesperrten Felder */
  id: string;
  /** «Verknüpfung mit hitobito aufheben» (nur mit integrations.manage + participants.manage) */
  onUnlink?: () => void;
  busy?: boolean;
  /** Kurzfassung (Mein Konto: nur die Login-Adresse) */
  text?: string;
};

/**
 * Kennzeichnung «Verwaltet über hitobito (jubla.db/MiData/cevi.db)» mit Hinweis, wo man die Angaben
 * ändert: Link zur Person in hitobito (nur wenn das Backend ihn sicher ableiten konnte, sonst nur
 * der Name der Instanz). Datenhoheit 1.12, Backend services/connections/hitobito/ownership.py.
 * Bewusst zurückhaltend: graue Hinweiszeile mit Schloss statt farbiger Box, Aktionen als Textlinks.
 * Die gesperrten Felder selbst zeigt LockedField (components/ui/locked-field.tsx) mit
 * aria-describedby auf diesen Hinweis.
 */
export function HitobitoManagedNotice({ person, id, onUnlink, busy = false, text }: Props) {
  const t = useTranslations("common.hitobitoManaged");
  const source = hitobitoSourceName(t, person.external_source, person.external_source_name);
  return (
    <div className="hitobito-managed" id={id} role="note">
      <ActionIcon name="lock" className="hitobito-managed-icon" width={14} height={14} />
      <p className="hitobito-managed-text">
        <span className="hitobito-managed-title">{t("title", { source })}</span>{" "}
        <span>{text ?? t("text", { source })}</span>
      </p>
      <div className="hitobito-managed-actions">
        {person.external_url ? (
          <a className="hitobito-managed-link" href={person.external_url} target="_blank" rel="noopener noreferrer">
            {t("open", { source })}
            <span aria-hidden="true"> ↗</span>
            <span className="visually-hidden"> {t("newTab")}</span>
          </a>
        ) : (
          <span>{t("changeIn", { source })}</span>
        )}
        {onUnlink ? (
          <button type="button" className="hitobito-managed-link hitobito-managed-unlink" disabled={busy} onClick={onUnlink}>{t("unlink", { source })}</button>
        ) : null}
      </div>
    </div>
  );
}
