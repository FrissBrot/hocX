"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { useLocale, useTranslations } from "next-intl";

import { useContactDialogs } from "@/components/contacts/contact-dialogs";
import { useContact } from "@/components/contacts/use-contact";
import { LoadState } from "@/components/ui/load-state";
import { HitobitoManagedNotice, hitobitoManagedContact } from "@/components/participants/hitobito-managed-notice";
import { PersonCard } from "@/components/participants/person-card";
import { ExtraIcon, type ExtraIconName } from "@/components/participants/person-icons-extra";
import { requestStepUp } from "@/lib/api/client";
import type { ExternalOwnership } from "@/types/api";
import { addressLines, formatPhone, hasContactDetails, type PersonContact } from "@/lib/contacts/contact-format";
import { formatDate } from "@/lib/utils/format";

type Props = {
  personId: string;
  displayName: string;
  /** Bearbeiten, Verlauf, «Wert samt Verlauf entfernen»: participants.manage (zusätzlich zum Leserecht) */
  canEdit: boolean;
  /** Übername ist geändert (Kopf der Personenseite nachführen) */
  onNicknameChange?: (nickname: string | null) => void;
  /** Datenhoheit (P6): führt die hitobito-Verbindung Kontaktfelder dieser Person, erscheint ein Hinweis */
  ownership?: ExternalOwnership | null;
};

/**
 * Karte «Kontaktdaten» auf der Personenseite (1.17, P2). Erscheint nur mit dem Recht
 * participants.contact_details (die Seite rendert sie sonst gar nicht, kein Existenz-Orakel). Ohne
 * MFA-Nachweis der Sitzung meldet das Backend 403 contact_details_mfa_required: dann ein Hinweis mit
 * Bestätigung über den zweiten Faktor (Step-up) statt der Daten.
 */
/** Alter in vollen Jahren aus einem ISO-Datum (JJJJ-MM-TT), sonst null */
function ageInYears(iso: string): number | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!match) return null;
  const now = new Date();
  const month = now.getMonth() + 1;
  const birthdayPending = month < Number(match[2]) || (month === Number(match[2]) && now.getDate() < Number(match[3]));
  const years = now.getFullYear() - Number(match[1]) - (birthdayPending ? 1 : 0);
  return Math.max(years, 0) === years && Math.min(years, 130) === years ? years : null;
}

export function PersonContactSection({ personId, displayName, canEdit, onNicknameChange, ownership }: Props) {
  const t = useTranslations("contactDetails");
  const tManaged = useTranslations("common.hitobitoManaged");
  const locale = useLocale();
  const path = `/api/participants/${encodeURIComponent(personId)}/contact`;
  const { load, reload, set } = useContact(path);
  const dialogs = useContactDialogs();
  const [stepUpFailed, setStepUpFailed] = useState(false);

  async function confirmFactor() {
    const confirmed = await requestStepUp(t("mfa.stepUpDescription"));
    if (!confirmed) return;
    // Nur mit Code oder Passkey gilt die Sitzung als mit zweitem Faktor bestätigt (Passwort reicht nicht)
    setStepUpFailed(!(await reload()));
  }

  const loadedNickname = load.state === "ready" ? load.contact.nickname : undefined;
  useEffect(() => {
    if (loadedNickname !== undefined) onNicknameChange?.(loadedNickname);
  }, [loadedNickname, onNicknameChange]);

  function saved(contact: PersonContact) {
    set(contact);
    dialogs.close();
  }

  const contact = load.state === "ready" ? load.contact : null;
  const empty = t("emptyValue");
  const address = contact ? addressLines(contact, locale) : [];
  const age = contact?.birthdate ? ageInYears(contact.birthdate) : null;
  const rows: { key: string; icon: ExtraIconName; label: string; value: ReactNode }[] = contact ? [
    { key: "address", icon: "home", label: t("labels.address"), value: address.length ? address.map((line) => <span key={line}>{line}</span>) : empty },
    {
      key: "phone_mobile", icon: "phone", label: t("fields.phone_mobile"),
      value: contact.phone_mobile ? <a href={`tel:${contact.phone_mobile}`}>{formatPhone(contact.phone_mobile)}</a> : empty,
    },
    {
      key: "phone_other", icon: "phone", label: t("fields.phone_other"),
      value: contact.phone_other ? <a href={`tel:${contact.phone_other}`}>{formatPhone(contact.phone_other)}</a> : empty,
    },
    {
      key: "birthdate", icon: "cake", label: t("fields.birthdate"),
      value: contact.birthdate ? <span className="num">{formatDate(contact.birthdate)}{age !== null ? <span className="pp-note">{t("age", { years: age })}</span> : null}</span> : empty,
    },
  ] : [];

  const actions = contact && canEdit ? (
    <>
      <button type="button" className="button-ghost" onClick={() => void dialogs.show("history")}>
        <ExtraIcon name="history" size={14} /> {t("actions.history")}
      </button>
      <button type="button" className="button-secondary button-ghost" onClick={() => void dialogs.show("edit")}>{t("actions.edit")}</button>
    </>
  ) : null;

  return (
    <PersonCard id="person-contact" icon={<ExtraIcon name="phone" />} title={t("title")} actions={actions} testId="person-contact-section">
      {load.state === "loading" || load.state === "failed" ? (
        <LoadState failed={load.state === "failed"} onRetry={() => void reload()} />
      ) : load.state === "mfa" ? (
        <div className="pp-lock" data-testid="person-contact-mfa">
          <span className="pp-lock-icon"><ExtraIcon name="lock" size={18} /></span>
          <div>
            <strong>{t("mfa.title")}</strong>
            <p role="status">{stepUpFailed ? t("mfa.stillMissing") : t("mfa.message")}</p>
            <Link href="/profile/security" className="person-section-link">{t("mfa.setup")}</Link>
          </div>
          <button type="button" className="button-secondary" onClick={() => void confirmFactor()}>{t("mfa.confirm")}</button>
        </div>
      ) : contact ? (
        <>
          {ownership && hitobitoManagedContact(ownership) ? (
            <HitobitoManagedNotice person={ownership} id="person-contact-managed" text={tManaged("contactText", {
              source: ownership.external_source_name ?? ownership.external_source ?? "",
            })} />
          ) : null}
          {hasContactDetails(contact) ? (
            <ul className="pp-contact-list">
              {rows.map((row) => (
                <li key={row.key} data-testid={`contact-fact-${row.key}`}>
                  <span className="pp-contact-icon"><ExtraIcon name={row.icon} size={14} /></span>
                  <span className="pp-contact-key">{row.label}</span>
                  <span className="pp-contact-value">{row.value}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">{t("person.empty")}</p>
          )}
          <p className="pp-foot">
            <ExtraIcon name="info" size={13} />
            <span>{canEdit ? t("person.note") : t("person.readOnly")}</span>
            {contact.updated_at ? <span>{t("updatedAt", { date: formatDate(contact.updated_at) })}</span> : null}
          </p>
        </>
      ) : null}

      {contact && dialogs.Edit ? (
        <dialogs.Edit
          path={path}
          title={t("edit.titleFor", { name: displayName })}
          description={t("edit.descriptionOther")}
          contact={contact}
          onClose={dialogs.close}
          onSaved={saved}
        />
      ) : null}
      {contact && dialogs.History ? (
        <dialogs.History
          path={path}
          title={t("history.titleFor", { name: displayName })}
          description={t("history.descriptionOther")}
          contact={contact}
          onClose={dialogs.close}
          onErased={() => void reload()}
        />
      ) : null}
    </PersonCard>
  );
}
