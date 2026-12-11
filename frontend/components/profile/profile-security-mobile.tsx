"use client";

import { useEffect, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import type { Route } from "next";
import { useLocale, useTranslations } from "next-intl";

import { PmButtonRow, PmGroup, PmHeader, PmInfoRow } from "@/components/profile/profile-mobile-ui";
import { MfaProfilePanel } from "@/components/security/mfa-profile-panel";
import { PasswordChangePanel } from "@/components/security/password-change-panel";
import { securityActivityKey } from "@/components/security/security-activity-panel";
import { SessionsPanel } from "@/components/security/sessions-panel";
import { Modal } from "@/components/ui/modal";
import { browserApiFetch } from "@/lib/api/client";
import { countryName } from "@/lib/utils/country";
import { formatDateTime } from "@/lib/utils/format";
import type { SecurityActivityItem } from "@/types/api";

/**
 * «Mein Profil › Sicherheit» auf dem Smartphone (Design «hocX Profil Mobile», Bildschirm 4):
 * MFA-Status, Anmeldung (Passwort ändern im Dialog), zweiter Faktor als Liste, angemeldete und
 * bekannte Geräte als Liste mit «Dieses Gerät», «Alle anderen Geräte abmelden» und die Aktivität
 * als eigene Ansicht (`?view=activity`). Gleiche Bausteine und Endpunkte wie am Computer.
 */
export function ProfileSecurityMobile({ email, displayName }: { email?: string; displayName?: string } = {}) {
  const t = useTranslations("security");
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [passwordOpen, setPasswordOpen] = useState(false);

  if (params?.get("view") === "activity") {
    return <ActivityView onBack={() => router.push(pathname as Route, { scroll: false })} backLabel={t("mobile.back")} />;
  }

  return (
    <>
      <MfaProfilePanel open variant="mobile" />
      <PmGroup label={t("mobile.signInTitle")}>
        <PmButtonRow icon="key" title={t("passwordChange.title")} sub={t("mobile.passwordSub")} onClick={() => setPasswordOpen(true)} />
      </PmGroup>
      <SessionsPanel open variant="mobile" />
      <PmGroup>
        <PmButtonRow
          icon="info"
          title={t("activity.title")}
          sub={t("activity.description")}
          onClick={() => router.push(`${pathname}?view=activity` as Route, { scroll: false })}
        />
      </PmGroup>
      {passwordOpen ? (
        <Modal open title={t("passwordChange.title")} onClose={() => setPasswordOpen(false)}>
          <PasswordChangePanel variant="plain" email={email} displayName={displayName} onDone={() => setPasswordOpen(false)} />
        </Modal>
      ) : null}
    </>
  );
}

/** Anmeldungen und Änderungen der letzten 30 Tage als Liste (statt Tabelle). */
function ActivityView({ onBack, backLabel }: { onBack: () => void; backLabel: string }) {
  const t = useTranslations("security.activity");
  const tSessions = useTranslations("security.sessions");
  const locale = useLocale();
  const [items, setItems] = useState<SecurityActivityItem[] | null>(null);
  const [failed, setFailed] = useState(false);
  const headingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    headingRef.current?.focus();
    let active = true;
    browserApiFetch<SecurityActivityItem[]>("/api/users/me/security-activity")
      .then((result) => {
        if (active) setItems(result);
      })
      .catch(() => {
        if (active) setFailed(true);
      });
    return () => {
      active = false;
    };
  }, []);

  const hasIncomplete = Boolean(items?.some((item) => item.kind === "login.mfa.incomplete"));
  return (
    <>
      <PmHeader backLabel={backLabel} onBack={onBack} title={t("title")} text={t("description")} headingRef={headingRef} />
      <PmGroup foot={hasIncomplete ? t("incompleteHelp") : undefined}>
        {failed ? <PmInfoRow title={t("loadFailed")} /> : null}
        {!failed && !items ? <PmInfoRow title={tSessions("loading")} /> : null}
        {items && items.length === 0 ? <PmInfoRow title={t("empty")} /> : null}
        {(items ?? []).map((item, index) => (
          <PmInfoRow
            key={`${item.at}-${index}`}
            title={
              <>
                {t(`kinds.${securityActivityKey(item.kind)}`)}
                {item.reason ? ` · ${t(`reasons.${item.reason}`)}` : ""}
              </>
            }
            sub={[
              formatDateTime(item.at, locale),
              item.device ?? tSessions("unknownDevice"),
              item.country ? tSessions("country", { country: countryName(item.country, locale) ?? item.country }) : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          />
        ))}
      </PmGroup>
    </>
  );
}
