"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { ratePercent } from "@/components/finances/vat-format";
import { browserApiFetch } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";
import { parseAmountInput } from "@/lib/utils/amount";
import { formatDate } from "@/lib/utils/format";
import type { InvoiceSettings, LedgerAccountChart, LedgerAccountNode, VatRate } from "@/types/api";

/** Tag nach einem ISO-Datum (UTC, ohne Zeitzonen-Verschiebung). */
function nextDayIso(iso: string): string {
  const [year, month, day] = iso.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day + 1)).toISOString().slice(0, 10);
}

type RateDraft = { key: string; code: string | null; label: string; percent: string; valid_from: string };


/** Prozent-Eingabe («8.1», «8,1») in Basispunkten; null = ungültig. */
function toBasisPoints(input: string): number | null {
  const value = parseAmountInput(input);
  if (value === null || value < 0 || value > 100) return null;
  return Math.round(value * 100);
}

/** Code eines neuen Satzes aus der Bezeichnung (gleiche Bezeichnung = gleicher Satz mit neuem «gültig ab»). */
function codeFromLabel(label: string, index: number): string {
  const slug = label
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 32);
  return slug || `rate_${index + 1}`;
}

/** Heutiges Datum (JJJJ-MM-TT, lokale Zeit) - «MWST abgerechnet bis» darf nicht in der Zukunft liegen. */
function localTodayIso(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

function rateDraft(rate: VatRate): RateDraft {
  return { key: crypto.randomUUID(), code: rate.code, label: rate.label, percent: ratePercent(rate.rate_bp), valid_from: rate.valid_from };
}

/**
 * Einstellungen der Rechnungen je Buch (F4, 1.18): QR-IBAN (bestimmt QR-Referenz), Präfix der
 * Rechnungsnummer und Zahlungsfrist in Tagen. GET/PUT /api/finance/invoices/settings?book=.
 */
export function InvoiceSettingsModal({
  bk,
  open,
  canWrite,
  focusIban = false,
  onClose,
  onSaved,
}: {
  bk: (path: string) => string;
  open: boolean;
  canWrite: boolean;
  /** Fokus beim Öffnen aufs IBAN-Feld (Sprung aus dem Hinweis «IBAN fehlt»). */
  focusIban?: boolean;
  onClose: () => void;
  /** Nach dem Speichern mit dem gespeicherten Stand (z. B. damit der Editor die IBAN neu kennt). */
  onSaved?: (saved: InvoiceSettings | null) => void;
}) {
  const t = useTranslations("finances");
  const showToast = useToast();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [ibanType, setIbanType] = useState<InvoiceSettings["qr_iban_type"]>("none");
  const [qrIban, setQrIban] = useState("");
  const [prefix, setPrefix] = useState("");
  const [terms, setTerms] = useState("30");
  // MWST-Ausweis (1.19): Schalter, Nummer, Steuerkonto, Rundung, Sätze mit «gültig ab»
  const [vatEnabled, setVatEnabled] = useState(false);
  const [vatNumber, setVatNumber] = useState("");
  const [vatAccountId, setVatAccountId] = useState<string | null>(null);
  const [vatRounding, setVatRounding] = useState<1 | 5>(1);
  const [rates, setRates] = useState<RateDraft[]>([]);
  const [suggestions, setSuggestions] = useState<NonNullable<InvoiceSettings["vat"]>["suggestions"]>([]);
  // «MWST abgerechnet bis» (2230): bis zu diesem Tag keine neuen MWST-wirksamen Belege
  const [settledUntil, setSettledUntil] = useState("");
  const [settledBefore, setSettledBefore] = useState("");
  // Laden fehlgeschlagen: nicht speichern (sonst gingen leere Felder als «aufheben» an den Server)
  const [loadFailed, setLoadFailed] = useState(false);
  const [liabilityAccounts, setLiabilityAccounts] = useState<LedgerAccountNode[]>([]);

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    setLoadFailed(false);
    browserApiFetch<InvoiceSettings>(bk("/api/finance/invoices/settings"))
      .then((data) => {
        setQrIban(data?.qr_iban ?? "");
        setIbanType(data?.qr_iban_type ?? "none");
        setPrefix(data?.invoice_prefix ?? "");
        setTerms(String(data?.payment_terms_days ?? 30));
        setVatEnabled(Boolean(data?.vat?.enabled));
        setVatNumber(data?.vat?.vat_number ?? "");
        setVatAccountId(data?.vat?.vat_account_id ?? null);
        setVatRounding(data?.vat?.rounding_rappen === 5 ? 5 : 1);
        setRates((data?.vat?.rates ?? []).map(rateDraft));
        setSuggestions(data?.vat?.suggestions ?? []);
        setSettledUntil(data?.vat?.settled_until ?? "");
        setSettledBefore(data?.vat?.settled_until ?? "");
      })
      .catch(() => setLoadFailed(true))
      .finally(() => setLoading(false));
    browserApiFetch<LedgerAccountChart>(bk("/api/finance/ledger-accounts"))
      .then((chart) =>
        setLiabilityAccounts((chart?.accounts ?? []).filter((a) => a.kind === "liability" && !a.is_group && !a.is_archived && !a.is_money_account))
      )
      .catch(() => setLiabilityAccounts([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const ratesInvalid = rates.some((r) => r.label.trim() === "" || toBasisPoints(r.percent) === null || r.valid_from === "");
  const settledInvalid = settledUntil !== "" && settledUntil > localTodayIso();
  const vatInvalid = (vatEnabled && (vatNumber.trim() === "" || rates.length === 0 || ratesInvalid)) || settledInvalid;
  // Früheres Datum oder Leeren lockert die Sperre: der Server verlangt dafür eine erneute Bestätigung
  const settledLowered = settledBefore !== "" && (settledUntil === "" || settledUntil < settledBefore);

  function applySuggestions() {
    const existing = new Set(rates.map((r) => r.code));
    const added = suggestions
      .filter((s) => !existing.has(s.code))
      .map((s) => ({
        key: crypto.randomUUID(),
        code: s.code,
        label: t(`invoices.vat.suggestion.${s.code}`),
        percent: ratePercent(s.rate_bp),
        valid_from: s.valid_from,
      }));
    setRates((cur) => [...cur, ...added]);
  }

  function accountName(account: LedgerAccountNode): string {
    const name = account.name ?? (account.template_key ? t(`categories.templates.${account.template_key}`) : "");
    return [account.number, name].filter(Boolean).join(" ");
  }

  const termsValue = Number(terms);
  const termsInvalid = terms.trim() === "" || !Number.isInteger(termsValue) || termsValue < 0 || termsValue > 365;

  async function save() {
    if (termsInvalid || vatInvalid || loadFailed) return;
    setSaving(true);
    try {
      const saved = await browserApiFetch<InvoiceSettings>(bk("/api/finance/invoices/settings"), {
        method: "PUT",
        body: JSON.stringify({
          qr_iban: qrIban.trim() || null,
          invoice_prefix: prefix.trim() || null,
          payment_terms_days: termsValue,
          vat: {
            enabled: vatEnabled,
            vat_number: vatNumber.trim() || null,
            vat_account_id: vatAccountId,
            rounding_rappen: vatRounding,
            rates: rates.map((r, index) => ({
              code: r.code ?? codeFromLabel(r.label, index),
              label: r.label.trim(),
              rate_bp: toBasisPoints(r.percent) ?? 0,
              valid_from: r.valid_from,
            })),
            settled_until: settledUntil || null,
          },
        }),
      });
      setIbanType(saved?.qr_iban_type ?? "none");
      showToast(t("invoices.settingsSaved"), "success");
      onSaved?.(saved ?? null);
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
          {loadFailed ? <StatusBanner tone="error" message={t("invoices.settingsLoadFailed")} /> : null}
          {ibanType === "none" ? (
            <StatusBanner tone="warning" message={t("invoices.settingsNoIban")} />
          ) : (
            <StatusBanner tone="info" message={t(ibanType === "qr_iban" ? "invoices.settingsQrIban" : "invoices.settingsPlainIban")} />
          )}
          <p className="muted">{t("invoices.settingsScopeHint")}</p>
          <div className="field-stack-group">
            <label className="field-stack">
              <span className="field-label">{t("invoices.qrIban")}</span>
              <input value={qrIban} onChange={(e) => setQrIban(e.target.value)} maxLength={34} disabled={!canWrite} autoFocus={focusIban && canWrite} data-search-anchor="invoice-qr-iban" />
              <span className="field-help">{t("invoices.qrIbanHelp")}</span>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("invoices.invoicePrefix")}</span>
              <input value={prefix} onChange={(e) => setPrefix(e.target.value)} maxLength={16} disabled={!canWrite} data-search-anchor="invoice-prefix" />
              <span className="field-help">{t("invoices.invoicePrefixHelp")}</span>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("invoices.paymentTerms")}</span>
              <input inputMode="numeric" value={terms} onChange={(e) => setTerms(e.target.value)} disabled={!canWrite} aria-invalid={termsInvalid || undefined} data-search-anchor="invoice-payment-terms" />
              <span className="field-help">{t("invoices.paymentTermsHelp")}</span>
            </label>
          </div>
          <fieldset className="invoice-fieldset invoice-vat-settings">
            <legend className="field-label">{t("invoices.vat.sectionTitle")}</legend>
            <Switch
              checked={vatEnabled}
              onChange={setVatEnabled}
              disabled={!canWrite}
              searchAnchor="invoice-vat"
              label={t("invoices.vat.enabled")}
              help={t("invoices.vat.enabledHelp")}
            />
            <StatusBanner tone="info" title={t("invoices.vat.noReturnTitle")} message={t("invoices.vat.noReturnText")} />
            {vatEnabled ? (
              <div className="field-stack-group">
                <label className="field-stack">
                  <span className="field-label">{t("invoices.vat.number")}</span>
                  <input
                    value={vatNumber}
                    onChange={(e) => setVatNumber(e.target.value)}
                    maxLength={40}
                    placeholder={t("invoices.vat.numberPlaceholder")}
                    disabled={!canWrite}
                    aria-invalid={vatEnabled && vatNumber.trim() === "" ? true : undefined}
                  />
                  <span className="field-help">{t("invoices.vat.numberHelp")}</span>
                </label>
                <div className="field-stack">
                  <span className="field-label">{t("invoices.vat.account")}</span>
                  <SearchableSelect
                    options={liabilityAccounts}
                    getId={(account) => account.id}
                    getLabel={accountName}
                    value={vatAccountId}
                    onChange={(account) => setVatAccountId(account?.id ?? null)}
                    placeholder={t("invoices.vat.accountAuto")}
                    disabled={!canWrite}
                  />
                  <span className="field-help">{t("invoices.vat.accountHelp")}</span>
                </div>
                <label className="field-stack">
                  <span className="field-label">{t("invoices.vat.rounding")}</span>
                  <Select value={String(vatRounding)} onChange={(e) => setVatRounding(e.target.value === "5" ? 5 : 1)} disabled={!canWrite}>
                    <option value="1">{t("invoices.vat.rounding1")}</option>
                    <option value="5">{t("invoices.vat.rounding5")}</option>
                  </Select>
                  <span className="field-help">{t("invoices.vat.roundingHelp")}</span>
                </label>
                <div className="field-stack">
                  <span className="field-label">{t("invoices.vat.rates")}</span>
                  <span className="field-help">{t("invoices.vat.ratesHelp")}</span>
                  {rates.length === 0 ? <p className="muted">{t("invoices.vat.noRates")}</p> : null}
                  {rates.map((rate) => (
                    <div key={rate.key} className="invoice-vat-rate-row">
                      <label className="field-stack">
                        <span className="field-label">{t("invoices.vat.rateLabel")}</span>
                        <input
                          value={rate.label}
                          maxLength={60}
                          disabled={!canWrite}
                          onChange={(e) => setRates((cur) => cur.map((r) => (r.key === rate.key ? { ...r, label: e.target.value } : r)))}
                        />
                      </label>
                      <label className="field-stack">
                        <span className="field-label">{t("invoices.vat.ratePercent")}</span>
                        <input
                          inputMode="decimal"
                          value={rate.percent}
                          disabled={!canWrite}
                          aria-invalid={toBasisPoints(rate.percent) === null ? true : undefined}
                          onChange={(e) => setRates((cur) => cur.map((r) => (r.key === rate.key ? { ...r, percent: e.target.value } : r)))}
                        />
                      </label>
                      <label className="field-stack">
                        <span className="field-label">{t("invoices.vat.rateValidFrom")}</span>
                        <DateInput
                          value={rate.valid_from}
                          disabled={!canWrite}
                          onChange={(value) => setRates((cur) => cur.map((r) => (r.key === rate.key ? { ...r, valid_from: value } : r)))}
                        />
                      </label>
                      {canWrite ? (
                        <button
                          type="button"
                          className="button-icon-soft-danger"
                          aria-label={t("invoices.vat.removeRate")}
                          onClick={() => setRates((cur) => cur.filter((r) => r.key !== rate.key))}
                        >
                          ✕
                        </button>
                      ) : null}
                    </div>
                  ))}
                  {canWrite ? (
                    <div className="u-flex u-wrap u-gap-2">
                      <button
                        type="button"
                        className="button-secondary"
                        onClick={() =>
                          setRates((cur) => [...cur, { key: crypto.randomUUID(), code: null, label: "", percent: "", valid_from: "" }])
                        }
                      >
                        {t("invoices.vat.addRate")}
                      </button>
                      {suggestions.some((s) => !rates.some((r) => r.code === s.code)) ? (
                        <button type="button" className="button-ghost" onClick={applySuggestions}>
                          {t("invoices.vat.applySuggestions")}
                        </button>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              </div>
            ) : null}
            {vatEnabled || settledBefore ? (
              <label className="field-stack" data-search-anchor="invoice-vat-settled">
                <span className="field-label">{t("invoices.vat.settledUntil")}</span>
                <DateInput
                  aria-label={t("invoices.vat.settledUntil")}
                  value={settledUntil}
                  onChange={setSettledUntil}
                  disabled={!canWrite}
                  max={localTodayIso()}
                  aria-invalid={settledInvalid ? true : undefined}
                />
                <span className="field-help">{t("invoices.vat.settledUntilHelp")}</span>
                {settledInvalid ? <span className="field-error">{t("invoices.vat.settledUntilFuture")}</span> : null}
                {settledLowered && canWrite ? (
                  <StatusBanner tone="warning" title={t("invoices.vat.settledUntilLoweredTitle")}
                    message={settledUntil
                      ? t("invoices.vat.settledUntilLoweredRange", { from: formatDate(nextDayIso(settledUntil)), to: formatDate(settledBefore) })
                      : t("invoices.vat.settledUntilLoweredAll", { to: formatDate(settledBefore) })} />
                ) : null}
              </label>
            ) : null}
          </fieldset>
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={onClose}>
              {t("invoices.close")}
            </button>
            {canWrite ? (
              <button type="button" className="button-primary" onClick={save} disabled={saving || termsInvalid || vatInvalid || loadFailed} data-help-id="finances.invoices.settings">
                {t("invoices.save")}
              </button>
            ) : null}
          </div>
        </>
      )}
    </Modal>
  );
}
