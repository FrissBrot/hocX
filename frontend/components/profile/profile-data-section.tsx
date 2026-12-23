"use client";

import { useTranslations } from "next-intl";

import { ProfileCallout, ProfileCard } from "@/components/profile/profile-blocks";
import { ProfileIcon, type ProfileIconName } from "@/components/profile/profile-icons";
import { ProtectedExportForm } from "@/components/ui/protected-export-modal";

// Inhalt der Selbstauskunft wie backend/app/services/data_export/personal.py::collect
const CONTENTS: { key: string; icon: ProfileIconName }[] = [
  { key: "account", icon: "user" },
  { key: "attendance", icon: "calendar" },
  { key: "tasks", icon: "check" },
  { key: "files", icon: "file" },
  { key: "security", icon: "shield" },
];

/** Bereich «Meine Daten»: was der Export enthält, passwortgeschützter Download, Konto löschen. */
export function ProfileDataSection({ tenantName }: { tenantName: string }) {
  const t = useTranslations("settings.profilePage.data");
  const tModal = useTranslations("settings.profileModal");
  return (
    <>
      <ProfileCard width="half" title={t("contentsTitle")}>
        <ul className="profile-list">
          {CONTENTS.map((item) => (
            <li key={item.key} className="profile-row">
              <span className="profile-row-icon" aria-hidden="true">
                <ProfileIcon name={item.icon} size={18} />
              </span>
              <span className="profile-row-text">
                <strong>{t(`contents.${item.key}.title`)}</strong>
                <span className="field-help">{t(`contents.${item.key}.text`)}</span>
              </span>
            </li>
          ))}
        </ul>
      </ProfileCard>
      <ProfileCard width="half" title={t("exportTitle")} searchAnchor="profile-data-export">
        <ProtectedExportForm path="/api/users/me/personal-data" fallbackFilename="hocx-data.zip" submitLabel={tModal("personalData.download")} />
      </ProfileCard>
      <ProfileCallout title={t("deleteTitle")}>
        {tenantName ? t("deleteText", { tenant: tenantName }) : t("deleteTextNoTenant")}
      </ProfileCallout>
    </>
  );
}
