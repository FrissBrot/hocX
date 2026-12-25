"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

/**
 * Hinweis unter einem Konto-Auswahlfeld (Beitragsart, Lieferantenrechnung, Finanzbeschluss): Laden fehlgeschlagen oder
 * im Buch gibt es keine passende Kategorie - statt eines stummen «Keine Ergebnisse», mit Weg zum Anlegen.
 */
export function PostingAccountsHint({ state, kind }: { state: "error" | "empty" | null; kind: "income" | "expense" | "any" }) {
  const t = useTranslations("finances");
  if (!state) return null;
  return (
    <p className={`status-banner status-${state === "error" ? "error" : "info"}`} role={state === "error" ? "alert" : undefined}>
      <span>
        {state === "error" ? t("postingAccounts.loadFailed") : t(`postingAccounts.none_${kind}`)}{" "}
        {state === "empty" ? <Link href="/finances/years">{t("postingAccounts.createLink")}</Link> : null}
      </span>
    </p>
  );
}
