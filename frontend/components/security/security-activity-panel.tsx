"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ProfileCard } from "@/components/profile/profile-blocks";
import { DataTable } from "@/components/ui/data-table";
import { browserApiFetch } from "@/lib/api/client";
import { COUNTRY_SOURCE_URL, countryName } from "@/lib/utils/country";
import { formatDateTime } from "@/lib/utils/format";
import type { SecurityActivityItem } from "@/types/api";

// Übersetzungsschlüssel ohne Punkte (next-intl liest Punkte als Verschachtelung): login.mfa.incomplete -> login_mfa_incomplete
export function securityActivityKey(kind: string): string {
  return kind.replaceAll(".", "_");
}

/**
 * «Sicherheitsaktivität» im Profil › Sicherheit (1.10): eigene Anmeldungen und Änderungen der
 * letzten 30 Tage. «Anmeldung nicht abgeschlossen – zweiter Faktor» erscheint bewusst neutral (kein
 * Warn-Badge): abbrechen oder sich vertippen passiert allen. Nur Gerät (grob) und Land, keine IP.
 */
export function SecurityActivityPanel({ open }: { open: boolean }) {
  const t = useTranslations("security.activity");
  const tSessions = useTranslations("security.sessions");
  const locale = useLocale();
  const [items, setItems] = useState<SecurityActivityItem[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!open) return;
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
  }, [open]);

  const hasIncomplete = Boolean(items?.some((item) => item.kind === "login.mfa.incomplete"));
  const hasCountry = Boolean(items?.some((item) => item.country));
  return (
    <ProfileCard title={t("title")} description={t("description")}>
      <DataTable
        emptyMessage={failed ? t("loadFailed") : items ? t("empty") : tSessions("loading")}
        columns={[{ key: "time", label: t("columns.time"), numeric: true }, t("columns.event"), t("columns.device")]}
      >
        {(items ?? []).map((item, index) => (
          <tr key={`${item.at}-${index}`}>
            <td className="num">{formatDateTime(item.at, locale)}</td>
            <td>
              {t(`kinds.${securityActivityKey(item.kind)}`)}
              {item.reason ? <span className="field-help security-activity-reason">{t(`reasons.${item.reason}`)}</span> : null}
            </td>
            <td>
              {item.device ?? tSessions("unknownDevice")}
              {item.country ? (
                <span className="field-help sessions-country">{tSessions("country", { country: countryName(item.country, locale) ?? item.country })}</span>
              ) : null}
            </td>
          </tr>
        ))}
      </DataTable>
      {hasIncomplete ? <p className="field-help">{t("incompleteHelp")}</p> : null}
      {hasCountry ? (
        <p className="field-help">
          {tSessions.rich("countrySource", {
            link: (chunks) => <a href={COUNTRY_SOURCE_URL} target="_blank" rel="noopener noreferrer">{chunks}</a>,
          })}
        </p>
      ) : null}
    </ProfileCard>
  );
}
