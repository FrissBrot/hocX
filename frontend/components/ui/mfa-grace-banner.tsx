"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { formatDateTime } from "@/lib/utils/format";

const DISMISS_KEYS = { mfa: "hocx-mfa-grace-dismissed", passkey: "hocx-passkey-grace-dismissed" } as const;
// Übersetzungsgruppe je Art: security.grace bzw. security.passkeyGrace (1.13)
const TEXT_KEYS = { mfa: "grace", passkey: "passkeyGrace" } as const;

/**
 * Hinweis während der 3-Tage-Frist (Migration 0192): MFA ist für dieses bestehende Konto neu
 * Pflicht, eingerichtet ist noch nichts. «Später» blendet ihn nur für diese Browser-Sitzung aus -
 * er kommt wieder, bis die Frist um ist; danach führt die Anmeldung direkt in die Einrichtung.
 */
export function MfaGraceBanner({
  until,
  onSetup,
  kind = "mfa",
}: {
  until: string | null | undefined;
  onSetup: () => void;
  /** passkey (1.13): Frist der Passkey-Pflicht statt der MFA-Pflicht */
  kind?: "mfa" | "passkey";
}) {
  const DISMISS_KEY = DISMISS_KEYS[kind];
  const textKey = TEXT_KEYS[kind];
  const t = useTranslations("security");
  const locale = useLocale();
  const [dismissed, setDismissed] = useState(true);

  useEffect(() => {
    try {
      // Nur ein Merker, kein Wert aus der Sitzung im Speicher (CodeQL «clear text storage»)
      setDismissed(window.sessionStorage.getItem(DISMISS_KEY) === "1");
    } catch {
      setDismissed(false);
    }
  }, [until, DISMISS_KEY]);

  if (!until || dismissed) return null;

  function dismiss() {
    setDismissed(true);
    try {
      window.sessionStorage.setItem(DISMISS_KEY, "1");
    } catch {
      // ohne Speicher erscheint der Hinweis beim nächsten Laden wieder
    }
  }

  return (
    <div className="mfa-grace-banner" role="status">
      <div className="mfa-grace-text">
        <strong>{t(`${textKey}.title`)}</strong>
        <span className="muted">{t(`${textKey}.message`, { until: formatDateTime(until, locale) })}</span>
      </div>
      <button type="button" className="button-ghost" onClick={dismiss}>{t(`${textKey}.later`)}</button>
      <button type="button" className="button-primary" onClick={onSetup}>{t(`${textKey}.setup`)}</button>
    </div>
  );
}


/**
 * Sperrfrist nach «Passwort vergessen» ohne zweiten Faktor (1.13, Bedrohungsmodell TM-03): sensible
 * Aktionen (Login-Adresse, Faktor hinzufügen, Exporte, Claude-Verbindung, Rechte) sind bis dahin
 * gesperrt. Nur Hinweis, nicht ausblendbar - er verschwindet mit dem Ende der Frist.
 */
export function ResetCooldownBanner({ until }: { until: string | null | undefined }) {
  const t = useTranslations("security");
  const locale = useLocale();
  if (!until) return null;
  return (
    <div className="mfa-grace-banner" role="status">
      <div className="mfa-grace-text">
        <strong>{t("resetCooldown.title")}</strong>
        <span className="muted">{t("resetCooldown.message", { until: formatDateTime(until, locale) })}</span>
      </div>
    </div>
  );
}
