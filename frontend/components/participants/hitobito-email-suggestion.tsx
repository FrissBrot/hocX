"use client";

import { useTranslations } from "next-intl";

import type { ExternalOwnership } from "@/types/api";

type Props = {
  person: ExternalOwnership;
  /** Name der verbundenen Datenbank (MiData, jubla.db, cevi.db …) */
  source: string;
  busy?: boolean;
  onAccept: () => void;
  onIgnore: () => void;
  /** Smartphone: Knöpfe untereinander in voller Breite */
  compact?: boolean;
};

/**
 * Vorschlag für die Login-Adresse aus der Mitgliederdatenbank (Nutzer-Entscheid 03.12.2026): eine
 * abweichende Adresse wird nie automatisch übernommen. «Übernehmen» startet den Bestätigungsweg
 * (Link an die neue Adresse, Hinweis an die bisherige), «Ignorieren» blendet nur den Hinweis aus -
 * danach bleibt die dezente Aktion «E-Mail aus … übernehmen». Backend: people.accept/ignore_email_suggestion.
 */
export function HitobitoEmailSuggestion({ person, source, busy = false, onAccept, onIgnore, compact = false }: Props) {
  const t = useTranslations("common.hitobitoManaged.suggestion");
  const email = person.external_email_suggestion;
  if (!email) return null;
  if (person.external_email_suggestion_hidden) {
    return (
      <div className="hitobito-suggestion-quiet">
        <button type="button" className="button-ghost" disabled={busy} onClick={onAccept} aria-label={t("acceptHiddenLabel", { source, email })}>
          {t("acceptHidden", { source })}
        </button>
      </div>
    );
  }
  return (
    <div className={compact ? "hitobito-suggestion hitobito-suggestion-compact" : "hitobito-suggestion"} role="status">
      <div className="hitobito-suggestion-text">
        <strong>{t("title", { source, email })}</strong>
        <span>{t("help")}</span>
      </div>
      <div className="hitobito-suggestion-actions">
        <button type="button" className="button-secondary" disabled={busy} onClick={onAccept}>{t("accept")}</button>
        <button type="button" className="button-ghost" disabled={busy} onClick={onIgnore}>{t("ignore")}</button>
      </div>
    </div>
  );
}
