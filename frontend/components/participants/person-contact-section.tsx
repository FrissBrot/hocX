"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ContactFacts } from "@/components/contacts/contact-facts";
import { useContactDialogs } from "@/components/contacts/contact-dialogs";
import { useContact } from "@/components/contacts/use-contact";
import { LoadState } from "@/components/ui/load-state";
import { StatusBanner } from "@/components/ui/status-banner";
import { requestStepUp } from "@/lib/api/client";
import { hasContactDetails, type PersonContact } from "@/lib/contacts/contact-format";
import { formatDate } from "@/lib/utils/format";

type Props = {
  personId: string;
  displayName: string;
  /** Bearbeiten, Verlauf, «Wert samt Verlauf entfernen»: participants.manage (zusätzlich zum Leserecht) */
  canEdit: boolean;
  /** Übername ist geändert (Kopf der Personenseite nachführen) */
  onNicknameChange?: (nickname: string | null) => void;
};

/**
 * Karte «Kontaktdaten» auf der Personenseite (1.17, P2). Erscheint nur mit dem Recht
 * participants.contact_details (die Seite rendert sie sonst gar nicht, kein Existenz-Orakel). Ohne
 * MFA-Nachweis der Sitzung meldet das Backend 403 contact_details_mfa_required: dann ein Hinweis mit
 * Bestätigung über den zweiten Faktor (Step-up) statt der Daten.
 */
export function PersonContactSection({ personId, displayName, canEdit, onNicknameChange }: Props) {
  const t = useTranslations("contactDetails");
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

  return (
    <section className="card section-card person-card" aria-labelledby="person-contact" data-testid="person-contact-section">
      <div className="person-card-intro">
        <h2 id="person-contact" className="person-section-title">{t("title")}</h2>
        <p className="person-card-description">{t("person.description")}</p>
        {contact?.updated_at ? <p className="person-card-description">{t("updatedAt", { date: formatDate(contact.updated_at) })}</p> : null}
      </div>
      <div className="person-card-body">
        {load.state === "loading" || load.state === "failed" ? (
          <LoadState failed={load.state === "failed"} onRetry={() => void reload()} />
        ) : load.state === "mfa" ? (
          <div className="field-stack" data-testid="person-contact-mfa">
            <StatusBanner tone="info" message={stepUpFailed ? t("mfa.stillMissing") : t("mfa.message")} />
            <div className="table-actions table-actions-start">
              <button type="button" className="button-secondary" onClick={() => void confirmFactor()}>{t("mfa.confirm")}</button>
              <Link href="/profile/security" className="person-section-link">{t("mfa.setup")}</Link>
            </div>
          </div>
        ) : contact ? (
          <>
            {hasContactDetails(contact) || contact.nickname ? (
              <ContactFacts contact={contact} />
            ) : (
              <p className="muted">{t("person.empty")}</p>
            )}
            {canEdit ? (
              <div className="table-actions table-actions-start">
                <button type="button" className="button-secondary" onClick={() => void dialogs.show("edit")}>{t("actions.edit")}</button>
                <button type="button" className="button-ghost" onClick={() => void dialogs.show("history")}>{t("actions.history")}</button>
              </div>
            ) : (
              <p className="field-help">{t("person.readOnly")}</p>
            )}
          </>
        ) : null}
      </div>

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
    </section>
  );
}
