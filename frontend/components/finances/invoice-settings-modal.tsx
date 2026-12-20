"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { browserApiFetch } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";
import type { InvoiceSettings } from "@/types/api";

/**
 * Einstellungen der Rechnungen je Buch (F4, 1.18): QR-IBAN (bestimmt QR-Referenz), Präfix der
 * Rechnungsnummer und Zahlungsfrist in Tagen. GET/PUT /api/finance/invoices/settings?book=.
 */
export function InvoiceSettingsModal({
  bk,
  open,
  canWrite,
  onClose,
}: {
  bk: (path: string) => string;
  open: boolean;
  canWrite: boolean;
  onClose: () => void;
}) {
  const t = useTranslations("finances");
  const showToast = useToast();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [ibanType, setIbanType] = useState<InvoiceSettings["qr_iban_type"]>("none");
  const [qrIban, setQrIban] = useState("");
  const [prefix, setPrefix] = useState("");
  const [terms, setTerms] = useState("30");

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    browserApiFetch<InvoiceSettings>(bk("/api/finance/invoices/settings"))
      .then((data) => {
        setQrIban(data?.qr_iban ?? "");
        setIbanType(data?.qr_iban_type ?? "none");
        setPrefix(data?.invoice_prefix ?? "");
        setTerms(String(data?.payment_terms_days ?? 30));
      })
      .catch(() => undefined)
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const termsValue = Number(terms);
  const termsInvalid = terms.trim() === "" || !Number.isInteger(termsValue) || termsValue < 0 || termsValue > 365;

  async function save() {
    if (termsInvalid) return;
    setSaving(true);
    try {
      const saved = await browserApiFetch<InvoiceSettings>(bk("/api/finance/invoices/settings"), {
        method: "PUT",
        body: JSON.stringify({ qr_iban: qrIban.trim() || null, invoice_prefix: prefix.trim() || null, payment_terms_days: termsValue }),
      });
      setIbanType(saved?.qr_iban_type ?? "none");
      showToast(t("invoices.settingsSaved"), "success");
      onClose();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "invoices.settingsSaveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal open={open} title={t("invoices.settingsTitle")} onClose={onClose}>
      {loading ? (
        <p className="muted">{t("invoices.loading")}</p>
      ) : (
        <>
          {ibanType === "none" ? (
            <StatusBanner tone="warning" message={t("invoices.settingsNoIban")} />
          ) : (
            <StatusBanner tone="info" message={t(ibanType === "qr_iban" ? "invoices.settingsQrIban" : "invoices.settingsPlainIban")} />
          )}
          <p className="muted">{t("invoices.settingsScopeHint")}</p>
          <div className="field-stack-group">
            <label className="field-stack">
              <span className="field-label">{t("invoices.qrIban")}</span>
              <input value={qrIban} onChange={(e) => setQrIban(e.target.value)} maxLength={34} disabled={!canWrite} />
              <span className="field-help">{t("invoices.qrIbanHelp")}</span>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("invoices.invoicePrefix")}</span>
              <input value={prefix} onChange={(e) => setPrefix(e.target.value)} maxLength={16} disabled={!canWrite} />
              <span className="field-help">{t("invoices.invoicePrefixHelp")}</span>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("invoices.paymentTerms")}</span>
              <input inputMode="numeric" value={terms} onChange={(e) => setTerms(e.target.value)} disabled={!canWrite} aria-invalid={termsInvalid || undefined} />
              <span className="field-help">{t("invoices.paymentTermsHelp")}</span>
            </label>
          </div>
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={onClose}>
              {t("invoices.close")}
            </button>
            {canWrite ? (
              <button type="button" className="button-primary" onClick={save} disabled={saving || termsInvalid} data-help-id="finances.invoices.settings">
                {t("invoices.save")}
              </button>
            ) : null}
          </div>
        </>
      )}
    </Modal>
  );
}
