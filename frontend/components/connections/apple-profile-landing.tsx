"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ProfileButton } from "@/components/connections/reminders-wizard";
import { RemindersGuide } from "@/components/connections/setup-guides";
import { StatusBanner } from "@/components/ui/status-banner";
import { tokenFromHash } from "@/lib/caldav";

/** Öffentliche Seite hinter dem QR-Code: liest das Ticket aus dem Fragment, entfernt es aus der
 * Adresszeile und bietet «Profil laden» an (echter Formular-POST). */
export function AppleProfileLanding() {
  const t = useTranslations("connections.profilePage");
  const [state, setState] = useState<{ token: string | null; expired: boolean } | null>(null);
  const read = useRef(false);

  useEffect(() => {
    // Nur einmal lesen: React (Strict Mode) führt Effekte in der Entwicklung doppelt aus, und nach
    // dem ersten Lauf ist das Fragment schon aus der Adresszeile entfernt
    if (read.current) return;
    read.current = true;
    const hash = window.location.hash;
    const token = tokenFromHash(hash);
    // Ticket nicht im Verlauf lassen (wie Domain-Bridge und Einladungslinks)
    if (hash) window.history.replaceState(null, "", window.location.pathname);
    setState({ token, expired: hash === "#expired" || !token });
  }, []);

  return (
    <main id="main-content" className="apple-profile-page">
      <section className="panel apple-profile-card" aria-labelledby="apple-profile-title">
        <h1 id="apple-profile-title" className="page-title">
          {t("title")}
        </h1>
        {state === null ? null : state.expired || !state.token ? (
          <StatusBanner tone="warning" message={t("expired")} />
        ) : (
          <>
            <p className="muted">{t("intro")}</p>
            <ProfileButton token={state.token} label={t("load")} />
            <RemindersGuide device="iphone" />
          </>
        )}
        <p className="field-help">{t("privacy")}</p>
      </section>
    </main>
  );
}
