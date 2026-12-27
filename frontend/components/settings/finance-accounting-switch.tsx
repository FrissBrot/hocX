"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { MethodBackModal } from "@/components/settings/finance-method-back";
import { MethodSwitchPreview } from "@/components/settings/finance-method-switch";
import { ProfileSection } from "@/components/settings/profile-section";
import { Modal } from "@/components/ui/modal";
import { useRadioGroupKeys } from "@/components/ui/segmented-control";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { reloadForSession } from "@/lib/session-caches";
import { formatDate } from "@/lib/utils/format";
import type { AccountingChartKey, AccountingSettings, FinanceBook } from "@/types/api";

const CHARTS: AccountingChartKey[] = ["jugendverein", "verein"];

/**
 * Einstellungen › Finanzen › Buchhaltung (F-Journal, 1.18, Mockup Nr. 27): die doppelte Buchhaltung
 * einschalten. In der Mehr-Bücher-Welt setzt das Einschalten das Standard-Buch auf die Methode
 * «double» (Backend accounting_service.update_settings) und blendet die Reiter Kontenplan, Journal
 * und Berichte für doppische Bücher ein. Schalter und zweistufiger Dialog laufen über
 * PUT /api/finance/accounting/settings (settings.manage + Feature accounting). Auditiert.
 */
export function FinanceAccountingSwitch({ initialSettings, readOnly = false, previewBook = null }: { initialSettings: AccountingSettings | null; readOnly?: boolean; previewBook?: FinanceBook | null }) {
  const t = useTranslations("tenantSettings.finance");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [settings, setSettings] = useState<AccountingSettings | null>(initialSettings);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [step, setStep] = useState<1 | 2>(1);
  const [chart, setChart] = useState<AccountingChartKey>(initialSettings?.preview_chart ?? "jugendverein");
  const [moneyNumbers, setMoneyNumbers] = useState<Record<string, string>>({});
  const [moneyAccounts, setMoneyAccounts] = useState<AccountingSettings["money_accounts"]>(initialSettings?.money_accounts ?? []);
  const [busy, setBusy] = useState(false);
  const [switchingBack, setSwitchingBack] = useState<FinanceBook | null>(null);
  // Kontenrahmen als Radio-Kartengruppe (Pfeiltasten, Pos1/Ende) – wie die Methode-Karten in
  // finance-books-settings (PR 548), damit der Dialog ganz ohne Maus bedienbar ist.
  const chartItemProps = useRadioGroupKeys(
    CHARTS.length,
    CHARTS.indexOf(chart),
    (index) => setChart(CHARTS[index]),
  );

  if (!settings || settings.feature === null) return null;
  const locked = readOnly || settings.feature !== "full";
  const enabled = settings.enabled;

  async function openWizard() {
    setChart(settings!.preview_chart);
    setStep(1);
    setMoneyNumbers({});
    setMoneyAccounts(settings!.money_accounts);
    setWizardOpen(true);
  }

  // Beim Schritt 2 die Geldkonten und Nummernvorschläge für die gewählte Vorlage laden
  async function goToStep2() {
    try {
      const preview = await browserApiFetch<AccountingSettings>(`/api/finance/accounting/settings?chart=${chart}`);
      if (preview) {
        setMoneyAccounts(preview.money_accounts);
        setMoneyNumbers(Object.fromEntries(preview.money_accounts.map((m) => [m.account_id, m.number ?? m.suggested_number ?? ""])));
      }
    } catch {
      /* Vorschau bleibt leer; die Nummern sind optional */
    }
    setStep(2);
  }

  async function enable() {
    if (busy) return;
    setBusy(true);
    try {
      const numbers: Record<string, string> = {};
      for (const [id, value] of Object.entries(moneyNumbers)) if (value.trim()) numbers[id] = value.trim();
      const next = await browserApiFetch<AccountingSettings>("/api/finance/accounting/settings", {
        method: "PUT",
        body: JSON.stringify({ enabled: true, chart, money_account_numbers: Object.keys(numbers).length ? numbers : undefined }),
      });
      setSettings(next);
      setWizardOpen(false);
      showToast(t("accountingOn"), "success");
      // Navigation, Features und Hooks zeigen danach die doppischen Reiter
      reloadForSession("/tenant-settings/finance");
    } catch (error) {
      const code = error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail ? String((error.detail as { code: unknown }).code) : "";
      showToast(code === "number_taken" || code === "number_reserved" ? t("accountingNumberTaken") : t("accountingSaveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function disable() {
    // Sicherer Weg (1.19): ein doppisch geführtes Standard-Buch erst über die Prüfliste auf das Kassenbuch umstellen
    // (Jahresbeginn, nichts umgebucht). Ausschalten selbst ist erst möglich, wenn kein Buch mehr doppelt ist.
    if (previewBook && previewBook.method === "double") {
      setSwitchingBack(previewBook);
      return;
    }
    const ok = await confirm({ title: t("accountingOffConfirmTitle"), message: t("accountingOffConfirmMessage"), confirmLabel: t("accountingOffConfirmLabel"), tone: "danger" });
    if (!ok) return;
    try {
      const next = await browserApiFetch<AccountingSettings>("/api/finance/accounting/settings", { method: "PUT", body: JSON.stringify({ enabled: false }) });
      setSettings(next);
      showToast(t("accountingOff"), "success");
      reloadForSession("/tenant-settings/finance");
    } catch (error) {
      const code = error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail ? String((error.detail as { code: unknown }).code) : "";
      showToast(code === "books_double" ? t("accountingOffBooksDouble") : t("accountingSaveFailed"), "error");
    }
  }

  return (
    <ProfileSection id="accounting" title={t("accountingTitle")} description={t("accountingDescription")}>
      <div className="tenant-profile-narrow finance-accounting-switch">
        {enabled ? (
          <>
            <p className="finance-accounting-state">
              <strong>{t("accountingEnabledLabel")}</strong>
              {settings.enabled_at ? <span className="muted"> {t("accountingSince", { date: formatDate(settings.enabled_at) })}</span> : null}
            </p>
            <p className="field-help">{t("accountingEnabledHelp")}</p>
            {!locked ? (
              <button type="button" className="button-danger-soft" onClick={() => void disable()} data-help-id="settings.finance.method_back">
                {previewBook && previewBook.method === "double" ? t("accountingTurnOffToCashbook") : t("accountingTurnOff")}
              </button>
            ) : null}
          </>
        ) : (
          <>
            <p className="field-help">{t("accountingConsequences")}</p>
            {settings.feature === "read_only" ? <p className="field-help">{t("accountingReadOnly")}</p> : null}
            <button type="button" className="button-primary" disabled={locked} onClick={() => void openWizard()}>{t("accountingTurnOn")}</button>
          </>
        )}
      </div>

      <Modal
        open={wizardOpen}
        size="m"
        title={t("accountingWizardTitle")}
        onClose={() => setWizardOpen(false)}
        footerStart={<span className="muted">{t("accountingStep", { step, total: 2 })}</span>}
        footer={
          <div className="modal-actions">
            {step === 2 ? <button type="button" className="button-ghost" onClick={() => setStep(1)}>{t("accountingBack")}</button> : null}
            <button type="button" className="button-ghost" onClick={() => setWizardOpen(false)}>{t("accountingCancel")}</button>
            {step === 1 ? (
              <button type="button" className="button-primary" onClick={() => void goToStep2()}>{t("accountingNext")}</button>
            ) : (
              <button type="button" className="button-primary" disabled={busy} onClick={() => void enable()}>{busy ? t("accountingSaving") : t("accountingTurnOn")}</button>
            )}
          </div>
        }
      >
        {step === 1 ? (
          <div className="finance-accounting-wizard">
            <p className="field-help">{t("accountingChartIntro")}</p>
            <div className="finance-accounting-charts" role="radiogroup" aria-label={t("accountingChartLabel")}>
              {CHARTS.map((key, index) => {
                const { ref, ...keys } = chartItemProps(index);
                return (
                  <button
                    key={key}
                    ref={ref}
                    type="button"
                    role="radio"
                    aria-checked={chart === key}
                    className={`finance-accounting-chart-card${chart === key ? " finance-accounting-chart-card-active" : ""}`}
                    onClick={() => setChart(key)}
                    {...keys}
                  >
                    <span className="finance-accounting-chart-name">{t(`accountingChart.${key}`)}</span>
                    <span className="muted finance-accounting-chart-desc">{t(`accountingChartDesc.${key}`)}</span>
                  </button>
                );
              })}
            </div>
            <p className="field-help">{t("accountingChartNote")}</p>
          </div>
        ) : (
          <div className="finance-accounting-wizard">
            <p className="field-help">{t("accountingMoneyIntro")}</p>
            {moneyAccounts.length === 0 ? (
              <p className="muted">{t("accountingNoMoney")}</p>
            ) : (
              <ul className="finance-accounting-money">
                {moneyAccounts.map((account) => (
                  <li key={account.account_id} className="finance-accounting-money-row">
                    <span className="finance-accounting-money-name">{account.finance_account_name}</span>
                    <input
                      className="finance-accounting-money-number"
                      value={moneyNumbers[account.account_id] ?? account.number ?? account.suggested_number ?? ""}
                      maxLength={9}
                      inputMode="numeric"
                      aria-label={t("accountingMoneyNumberAria", { name: account.finance_account_name })}
                      onChange={(e) => setMoneyNumbers((prev) => ({ ...prev, [account.account_id]: e.target.value }))}
                    />
                  </li>
                ))}
              </ul>
            )}
            <p className="field-help">{t("accountingMoneyNote")}</p>
            {/* 1.19 C3: genau die Eröffnungsbuchungen der offenen Rechnungen, die das Einschalten schreibt */}
            {previewBook ? <MethodSwitchPreview bookId={previewBook.id} chart={chart} currency={previewBook.currency} /> : null}
          </div>
        )}
      </Modal>
      <MethodBackModal
        book={switchingBack}
        onClose={() => setSwitchingBack(null)}
        onDone={() => { setSwitchingBack(null); reloadForSession("/tenant-settings/finance"); }}
      />
    </ProfileSection>
  );
}
