"use client";

import "@/app/styles/contacts.css";
import { useState } from "react";
import { useTranslations } from "next-intl";

import { ContactFacts } from "@/components/contacts/contact-facts";
import { useContactDialogs } from "@/components/contacts/contact-dialogs";
import { useContact } from "@/components/contacts/use-contact";
import { ProfileCard } from "@/components/profile/profile-blocks";
import { PmGroup } from "@/components/profile/profile-mobile-ui";
import { LoadState } from "@/components/ui/load-state";
import { StatusBanner } from "@/components/ui/status-banner";
import { requestStepUp } from "@/lib/api/client";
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
  const [stepUpFailed, setStepUpFailed] = useState(false);

  // Ohne zweiten Faktor in dieser Sitzung: Hinweis mit Bestätigung statt der Daten (kein Fehlerzustand)
  async function confirmFactor() {
    if (!(await requestStepUp(t("mfa.stepUpDescription")))) return;
    setStepUpFailed(!(await reload()));
  }

  function saved(next: PersonContact) {
    set(next);
    dialogs.close();
    onSaved?.(t("edit.savedToast"));
  }

  const body = load.state === "ready" && contact ? (
    <>
      <ContactFacts contact={contact} />
      <p className="field-help">{t("profile.foot")}</p>
      <div className="table-actions table-actions-start">
        <button type="button" className="button-secondary" data-help-id="profile.contact" onClick={() => void dialogs.show("edit")}>{t("actions.edit")}</button>
        <button type="button" className="button-ghost" onClick={() => void dialogs.show("history")}>{t("actions.historyOwn")}</button>
      </div>
    </>
  ) : load.state === "mfa" ? (
    <div className="grid" data-testid="profile-contact-mfa">
      <StatusBanner tone="info" message={`${t("mfa.title")}. ${stepUpFailed ? t("mfa.stillMissing") : t("profile.mfaMessage")}`} />
      <div className="table-actions table-actions-start">
        <button type="button" className="button-primary" onClick={() => void confirmFactor()}>{t("mfa.confirm")}</button>
      </div>
    </div>
  ) : (
    <LoadState failed={load.state === "failed"} onRetry={() => void reload()} />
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
      <PmGroup label={t("profile.title")} foot={t("profile.description")}>
        <div className="pm-card contact-profile-mobile" data-testid="profile-contact-section">{body}</div>
        {dialogNodes}
      </PmGroup>
    );
  }

  return (
    <ProfileCard width="full" title={t("profile.title")} description={t("profile.description")} className="contact-profile-card" searchAnchor="profile-contact">
      <div className="contact-profile-body" data-testid="profile-contact-section">{body}</div>
      {dialogNodes}
    </ProfileCard>
  );
}
