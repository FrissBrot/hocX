"use client";

import "@/app/styles/contacts.css";
import { useTranslations } from "next-intl";

import { ContactFacts } from "@/components/contacts/contact-facts";
import { useContactDialogs } from "@/components/contacts/contact-dialogs";
import { useContact } from "@/components/contacts/use-contact";
import { ProfileCard } from "@/components/profile/profile-blocks";
import { PmGroup } from "@/components/profile/profile-mobile-ui";
import { LoadState } from "@/components/ui/load-state";
import type { PersonContact } from "@/lib/contacts/contact-format";

const PATH = "/api/users/me/contact";

/**
 * «Mein Profil › Angaben» (1.17, P2): eigene Kontaktdaten (Übername, Adresse, Telefon,
 * Geburtsdatum) selbst bearbeiten und den eigenen Verlauf ansehen. Die Routen unter /users/me
 * nehmen keine Personen-ID entgegen; Änderungen wirken sofort (Quelle «selbst» im Verlauf).
 */
export function ProfileContactSection({ variant = "card", onSaved }: { variant?: "card" | "mobile"; onSaved?: (message: string) => void }) {
  const t = useTranslations("contactDetails");
  const { load, reload, set } = useContact(PATH);
  const dialogs = useContactDialogs();
  const contact = load.state === "ready" ? load.contact : null;

  function saved(next: PersonContact) {
    set(next);
    dialogs.close();
    onSaved?.(t("edit.savedToast"));
  }

  const body = load.state === "ready" && contact ? (
    <>
      <ContactFacts contact={contact} />
      <div className="table-actions table-actions-start">
        <button type="button" className="button-secondary" data-help-id="profile.contact" onClick={() => void dialogs.show("edit")}>{t("actions.edit")}</button>
        <button type="button" className="button-ghost" onClick={() => void dialogs.show("history")}>{t("actions.historyOwn")}</button>
      </div>
    </>
  ) : (
    <LoadState failed={load.state === "failed" || load.state === "mfa"} onRetry={() => void reload()} />
  );

  const dialogNodes = contact ? (
    <>
      {dialogs.Edit ? (
        <dialogs.Edit path={PATH} title={t("edit.titleOwn")} description={t("edit.descriptionOwn")} contact={contact} self onClose={dialogs.close} onSaved={saved} />
      ) : null}
      {dialogs.History ? (
        <dialogs.History path={PATH} title={t("history.titleOwn")} description={t("history.descriptionOwn")} contact={contact} onClose={dialogs.close} onErased={() => void reload()} />
      ) : null}
    </>
  ) : null;

  if (variant === "mobile") {
    return (
      <PmGroup label={t("title")} foot={t("profile.description")}>
        <div className="pm-card contact-profile-mobile" data-testid="profile-contact-section">{body}</div>
        {dialogNodes}
      </PmGroup>
    );
  }

  return (
    <ProfileCard width="full" title={t("title")} description={t("profile.description")} className="contact-profile-card">
      <div className="contact-profile-body" data-testid="profile-contact-section">{body}</div>
      {dialogNodes}
    </ProfileCard>
  );
}
