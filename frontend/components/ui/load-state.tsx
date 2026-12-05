"use client";

import { useTranslations } from "next-intl";

/**
 * Zustand eines Bereichs, der seine Daten im Browser lädt: «Wird geladen …» oder - wenn das Laden
 * gescheitert ist - ein klarer Fehlertext mit «Erneut laden». Nie endlos «Wird geladen …» nach
 * einem Fehler (1.12.2).
 *
 * failed: true (Standardtext) oder eigener Fehlertext; falsch = lädt noch.
 */
export function LoadState({
  failed,
  onRetry,
  loadingLabel,
}: {
  failed: boolean | string | null | undefined;
  onRetry: () => void;
  /** Eigener Ladetext des Bereichs (sonst common.loading) */
  loadingLabel?: string;
}) {
  const t = useTranslations("common");
  if (!failed) return <p className="muted load-state">{loadingLabel ?? t("loading")}</p>;
  return (
    <div className="load-state load-state-failed" role="status">
      <p className="muted">{typeof failed === "string" ? failed : t("loadFailed")}</p>
      <button type="button" className="button-secondary" onClick={onRetry}>
        {t("reload")}
      </button>
    </div>
  );
}
