"use client";

import { useTranslations } from "next-intl";

/**
 * Warnhinweis «IBAN fehlt» der Rechnungen (Editor): ohne IBAN gibt es keinen QR-Zahlteil. Mit
 * Bearbeitungsrecht führt der Knopf «IBAN erfassen» direkt zum IBAN-Feld (die Rechnungs-
 * Einstellungen des Buchs öffnen sich über `onCapture`), sonst steht da, wer die IBAN erfassen kann.
 * Mit `error` (IBAN vorhanden, aber ungültig) steht die Meldung statt «fehlt».
 */
export function IbanMissingBanner({ canWrite, error, onCapture }: { canWrite: boolean; error?: string | null; onCapture: () => void }) {
  const t = useTranslations("finances");
  return (
    <div className="invoice-editor-banner" role="status">
      <div>
        <strong>{error ? t("invoices.invalidIbanTitle") : t("invoices.noIbanTitle")}</strong>
        <p className="muted">{error ?? t("invoices.noIbanHint")}</p>
        {canWrite ? null : <p className="muted">{t("invoices.noIbanNoRight")}</p>}
      </div>
      {canWrite ? (
        <button type="button" className="button-secondary" onClick={onCapture} data-help-id="finances.invoices.captureIban">
          {t("invoices.noIbanAction")}
        </button>
      ) : null}
    </div>
  );
}
