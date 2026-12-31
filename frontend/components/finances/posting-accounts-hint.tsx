"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import { StatusBanner } from "@/components/ui/status-banner";

/**
 * Hinweis unter einem Konto-Auswahlfeld (Beitragsart, Lieferantenrechnung, Finanzbeschluss): Laden fehlgeschlagen oder
 * im Buch gibt es keine passende Kategorie - statt eines stummen «Keine Ergebnisse», mit Weg zum Anlegen
 * (Design 1.19 «Hinweise in Finanz-Formularen»: was fehlt, was es bewirkt, der Knopf nennt die Handlung).
 * `onRetry`: «Neu laden» lädt nur die Konten neu, die Eingaben im Formular bleiben.
 */
export function PostingAccountsHint({ state, kind, onRetry }: { state: "error" | "empty" | null; kind: "income" | "expense" | "any"; onRetry?: () => void }) {
  const t = useTranslations("finances");
  if (!state) return null;
  if (state === "error") {
    return (
      <StatusBanner
        tone="error"
        title={t("postingAccounts.loadFailedTitle")}
        message={onRetry ? t("postingAccounts.loadFailedRetry") : t("postingAccounts.loadFailed")}
        actions={onRetry ? <button type="button" className="button-secondary" onClick={onRetry}>{t("postingAccounts.retry")}</button> : undefined}
      />
    );
  }
  return (
    <StatusBanner
      tone="info"
      title={t(`postingAccounts.none_${kind}`)}
      message={t("postingAccounts.createHint")}
      actions={<Link className="button-secondary" href="/finances/years">{t("postingAccounts.createLink")}</Link>}
    />
  );
}
