"use client";

import { useTranslations } from "next-intl";

import { StatusBanner } from "@/components/ui/status-banner";

/**
 * Hinweis «IBAN fehlt» der Rechnungen (Editor, Design 1.19 «Hinweise in Finanz-Formularen»): was fehlt, was es
 * bewirkt, was zu tun ist. Mit Bearbeitungsrecht Warnung mit Knopf «IBAN erfassen» (die Rechnungs-Einstellungen
 * des Buchs öffnen sich über `onCapture`, ohne den Entwurf zu verlassen), ohne Recht Auskunft (info), wer die IBAN
 * erfassen kann. Mit `error` (IBAN vorhanden, aber ungültig) steht die Meldung statt «fehlt». `capturing`: die
 * Einstellungen sind offen, der Hinweis bleibt kurz und ohne Knopf.
 */
export function IbanMissingBanner({ canWrite, error, onCapture, capturing = false }: { canWrite: boolean; error?: string | null; onCapture: () => void; capturing?: boolean }) {
  const t = useTranslations("finances");
  const title = error ? t("invoices.invalidIbanTitle") : t("invoices.noIbanTitle");
  if (!canWrite) {
    return <StatusBanner tone="info" title={title} message={error ?? t("invoices.noIbanNoRight")} />;
  }
  return (
    <StatusBanner
      tone="warning"
      title={title}
      message={error ?? (capturing ? t("invoices.noIbanShort") : t("invoices.noIbanHint"))}
      actions={capturing ? undefined : (
        <button type="button" className="button-secondary" onClick={onCapture} data-help-id="finances.invoices.captureIban">
          {t("invoices.noIbanAction")}
        </button>
      )}
    />
  );
}
