"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import Link from "next/link";
import type { Route } from "next";

import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatTile } from "@/components/ui/stat-tile";
import { LockedField } from "@/components/ui/locked-field";
import { StatusBanner } from "@/components/ui/status-banner";
import { useReasonDialog } from "@/components/ui/reason-dialog";
import { InvoiceStatusBadge } from "@/components/finances/invoice-status";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { ratePercent } from "@/components/finances/vat-format";
import { browserApiFetch } from "@/lib/api/client";
import { getAndDownload } from "@/lib/download";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { parseAmountInput } from "@/lib/utils/amount";
import { formatDate, formatDateTime, formatMoney } from "@/lib/utils/format";
import type { FinanceAccount, InvoiceRead } from "@/types/api";
import { isDueDatePassed } from "@/lib/invoices/overdue";
import { swissDateToday } from "@/lib/utils/participant-membership";

type ActionModal = "none" | "pay" | "credit" | "cancel" | "block" | "writeOffDate" | "send";

function todayIso(): string {
  return swissDateToday();
}

/**
 * Detailansicht einer Rechnung (F4, 1.18): Kopf mit Status und Summen, Empfänger/Gläubiger,
 * Positionen, Verlauf (Ausstellung, Zustellungen, Zahlungen) und die Aktionen Ausstellen, Senden,
 * «Als bezahlt», Gutschrift und Storno. Zahlung/Gutschrift/Storno fragen im Dialog nach.
 */
export function InvoiceDetail({
  bk,
  currency,
  invoice,
  canWrite,
  onBack,
  onEdit,
  onChanged,
}: {
  bk: (path: string) => string;
  currency: string;
  invoice: InvoiceRead;
  canWrite: boolean;
  onBack: () => void;
  onEdit: (invoice: InvoiceRead) => void;
  onChanged: (invoice: InvoiceRead) => void;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const { requestReason, dialog: reasonDialog } = useReasonDialog();
  const money = (rp: number | null | undefined) => (rp == null ? "–" : formatMoney(rp / 100, currency, locale, { currencyFirst: true }));
  const vat = invoice.vat ?? null;

  const [busy, setBusy] = useState(false);
  const [modal, setModal] = useState<ActionModal>("none");
  const [moneyAccounts, setMoneyAccounts] = useState<FinanceAccount[]>([]);

  // Zahlungsdialog
  const [payAmount, setPayAmount] = useState("");
  const [payDate, setPayDate] = useState(todayIso());
  const [payAccount, setPayAccount] = useState<string | null>(null);
  const [payNote, setPayNote] = useState("");
  // Gutschrift
  const [creditAmount, setCreditAmount] = useState("");
  const [creditReason, setCreditReason] = useState("");
  const [creditDate, setCreditDate] = useState(todayIso());
  // Storno
  const [cancelReason, setCancelReason] = useState("");
  // Versand (1.19, Mockup «Rechnungs-PDF mit Stundennachweis»): Beilage und Personen im Versand-Dialog
  const [sendTimesheet, setSendTimesheet] = useState(false);
  const [sendPersons, setSendPersons] = useState(false);
  // Mahnsperre (1.19 M-a, Entscheid M6)
  const [blockReason, setBlockReason] = useState("");
  const [blockUntil, setBlockUntil] = useState("");

  const status = invoice.status;
  const canEdit = status === "draft";
  const canIssue = status === "draft";
  const canSend = status !== "draft" && status !== "cancelled" && status !== "written_off";
  const canPay = status === "issued" || status === "partially_paid";
  const canCredit = status === "issued" || status === "partially_paid";
  const canCancel = status === "issued";
  const canPdf = status !== "draft";
  const openPositive = invoice.open_rappen > 0;
  // Mahngebühren (1.19): belastet − erlassen, davon bezahlt; offene Gebühren stecken in open_rappen
  const fees = invoice.fees_rappen ?? 0;
  const feesPaid = invoice.fees_paid_rappen ?? 0;
  const feesOpen = fees - feesPaid;
  // Als Verlust ausgebucht (1.19): netto ausgebuchter Betrag (Rechnung + Gebühren), nicht «bezahlt»
  const writtenOff = invoice.payments.filter((p) => p.source === "write_off").reduce((sum, p) => sum + p.amount_rappen + (p.fee_rappen ?? 0), 0);
  const canWaive = (status === "issued" || status === "partially_paid") && feesOpen > 0;
  const pastDue = isDueDatePassed(invoice.due_date);
  const overdue = !!invoice.due_date && openPositive && (status === "issued" || status === "partially_paid") && pastDue;

  useEffect(() => {
    if (modal === "pay" && moneyAccounts.length === 0) {
      browserApiFetch<FinanceAccount[]>(bk("/api/finance/accounts"))
        .then((data) => setMoneyAccounts(data ?? []))
        .catch(() => setMoneyAccounts([]));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [modal]);

  function openPay() {
    setPayAmount((invoice.open_rappen / 100).toFixed(2));
    setPayDate(todayIso());
    setPayNote("");
    setModal("pay");
  }
  function openCredit() {
    setCreditAmount((Math.max(0, invoice.open_rappen - feesOpen) / 100).toFixed(2));  // Gutschrift nur auf die Rechnung, nicht auf Gebühren
    setCreditReason("");
    setCreditDate(todayIso());
    setModal("credit");
  }

  async function run(action: () => Promise<InvoiceRead>, successKey: string) {
    setBusy(true);
    try {
      const updated = await action();
      showToast(t(successKey), "success");
      setModal("none");
      onChanged(updated);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "invoices.actionFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function issue() {
    const ok = await confirm({ message: t("invoices.confirmIssue"), confirmLabel: t("invoices.issue") });
    if (!ok) return;
    void run(() => browserApiFetch<InvoiceRead>(`/api/finance/invoices/${invoice.id}/issue`, { method: "POST", body: JSON.stringify({}) }), "invoices.issued");
  }

  async function send() {
    if (hasTimesheet) {
      // Mit Beilage: Dialog mit Anhängen (Stundennachweis, Personen); die Adresse kommt immer vom Empfänger
      setSendTimesheet(invoice.timesheet_mode === "full" || invoice.timesheet_mode === "no_persons");
      setSendPersons(invoice.timesheet_mode === "full");
      setModal("send");
      return;
    }
    const ok = await confirm({ message: t("invoices.confirmSend"), confirmLabel: t("invoices.send") });
    if (!ok) return;
    void run(() => browserApiFetch<InvoiceRead>(`/api/finance/invoices/${invoice.id}/send`, { method: "POST", body: JSON.stringify({}) }), "invoices.sent");
  }

  function submitSend() {
    const mode = sendTimesheet ? (sendPersons ? "full" : "no_persons") : null;
    void run(async () => {
      if (mode !== (invoice.timesheet_mode ?? null)) {
        await browserApiFetch(`/api/finance/invoices/${invoice.id}/timesheet-mode`, { method: "PUT", body: JSON.stringify({ timesheet_mode: mode }) });
      }
      return browserApiFetch<InvoiceRead>(`/api/finance/invoices/${invoice.id}/send`, { method: "POST", body: JSON.stringify({}) });
    }, "invoices.sent");
  }

  function submitPayment() {
    const amount = parseAmountInput(payAmount);
    if (amount === null || !payAccount || !payDate) return;
    void run(
      () =>
        browserApiFetch<InvoiceRead>(`/api/finance/invoices/${invoice.id}/payments`, {
          method: "POST",
          body: JSON.stringify({ amount_rappen: Math.round(amount * 100), paid_on: payDate, finance_account_id: payAccount, note: payNote.trim() || null }),
        }),
      "invoices.paymentAdded"
    );
  }

  function submitCredit() {
    const amount = parseAmountInput(creditAmount);
    if (amount === null || creditReason.trim() === "") return;
    void run(
      () =>
        browserApiFetch<InvoiceRead>(`/api/finance/invoices/${invoice.id}/credit`, {
          method: "POST",
          body: JSON.stringify({ amount_rappen: Math.round(amount * 100), reason: creditReason.trim(), credit_date: creditDate || null }),
        }),
      "invoices.credited"
    );
  }

  function submitCancel() {
    if (cancelReason.trim() === "") return;
    void run(
      () => browserApiFetch<InvoiceRead>(`/api/finance/invoices/${invoice.id}/cancel`, { method: "POST", body: JSON.stringify({ reason: cancelReason.trim() }) }),
      "invoices.cancelled"
    );
  }

  async function waiveFees() {
    const reason = await requestReason({
      title: t("invoices.fees.waiveTitle"),
      description: t("invoices.fees.waiveDescriptionOpen", { fees: money(feesOpen), total: money(invoice.total_rappen) }),
      confirmLabel: t("invoices.fees.waive"),
    });
    if (!reason) return;
    void run(
      () => browserApiFetch<InvoiceRead>(`/api/finance/invoices/${invoice.id}/fees/waive`, { method: "POST", body: JSON.stringify({ reason }) }),
      "invoices.fees.waived"
    );
  }

  // Guthaben des Zahlers (1.19 Ü2): Vorschlag zur Verrechnung, die Kasse bestätigt
  const creditSuggestions = invoice.credit_suggestions ?? [];
  const creditTotal = creditSuggestions.reduce((sum, c) => sum + c.amount_rappen, 0);
  async function applyCredit() {
    const first = creditSuggestions[0];
    if (!first) return;
    const ok = await confirm({ message: t("credits.applyConfirm", { amount: money(Math.min(first.amount_rappen, invoice.open_rappen)) }),
      confirmLabel: t("credits.apply") });
    if (!ok) return;
    setBusy(true);
    try {
      await browserApiFetch(bk(`/api/finance/credit-balances/${first.id}/apply`), { method: "POST", body: JSON.stringify({ invoice_id: invoice.id }) });
      const updated = await browserApiFetch<InvoiceRead>(`/api/finance/invoices/${invoice.id}`);
      showToast(t("credits.applied"), "success");
      if (updated) onChanged(updated);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "credits.actionFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  // Ausbuchen gesperrt (MWST-Periode abgerechnet, 1.19 Design Nr. 112/126): Hinweis mit «Datum wählen»
  const [writeOffBlocked, setWriteOffBlocked] = useState<string | null>(null);
  const [writeOffDate, setWriteOffDate] = useState("");

  async function writeOff(on?: string) {
    const reason = await requestReason({
      title: t("invoices.writeOff.titleQuestion"),
      description: t("invoices.writeOff.description", { amount: money(invoice.open_rappen) }),
      confirmLabel: t("invoices.writeOff.confirm"),
      tone: "danger",
      notice: { title: t("invoices.writeOff.stepUpTitle"), message: t("invoices.writeOff.stepUpHint") },
    });
    if (!reason) return;
    setBusy(true);
    try {
      const updated = await browserApiFetch<InvoiceRead>(`/api/finance/invoices/${invoice.id}/write-off`, {
        method: "POST", body: JSON.stringify(on ? { reason, on } : { reason }), stepUpDescription: t("invoices.writeOff.stepUp"),
      });
      setWriteOffBlocked(null);
      setModal("none");
      showToast(t("invoices.writeOff.done"), "success");
      onChanged(updated);
    } catch (error) {
      const detail = (error ?? {}) as { detail?: { code?: string; message?: string } };
      if (detail.detail && typeof detail.detail === "object" && detail.detail.code === "vat_period_settled") {
        setWriteOffBlocked(detail.detail.message || t("errors.vat_period_settled"));
      } else {
        showToast(financeErrorMessage(error, t, "invoices.actionFailed"), "error");
      }
    } finally {
      setBusy(false);
    }
  }

  async function reverseWriteOff() {
    const reason = await requestReason({
      title: t("invoices.writeOff.reverseTitleQuestion"),
      description: t("invoices.writeOff.reverseDescriptionAmount", { amount: money(writtenOff) }),
      notice: { title: t("invoices.writeOff.stepUpTitle"), message: t("invoices.writeOff.stepUpHint") },
      confirmLabel: t("invoices.writeOff.reverse"),
    });
    if (!reason) return;
    void run(
      () => browserApiFetch<InvoiceRead>(`/api/finance/invoices/${invoice.id}/write-off/reverse`, {
        method: "POST", body: JSON.stringify({ reason }), stepUpDescription: t("invoices.writeOff.stepUp"),
      }),
      "invoices.writeOff.reversed"
    );
  }

  async function saveBlock() {
    if (!blockReason.trim()) return;
    setBusy(true);
    try {
      await browserApiFetch(bk(`/api/finance/invoices/${invoice.id}/reminder-block`), {
        method: "PUT", body: JSON.stringify({ reason: blockReason.trim(), until: blockUntil || null }),
      });
      onChanged({ ...invoice, reminder_block_reason: blockReason.trim(), reminder_block_until: blockUntil || null });
      setModal("none");
      showToast(t("invoices.reminderBlock.saved"), "success");
    } catch {
      showToast(t("invoices.reminderBlock.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function clearBlock() {
    setBusy(true);
    try {
      await browserApiFetch(bk(`/api/finance/invoices/${invoice.id}/reminder-block`), { method: "DELETE" });
      onChanged({ ...invoice, reminder_block_reason: null, reminder_block_until: null });
      showToast(t("invoices.reminderBlock.cleared"), "success");
    } catch {
      showToast(t("invoices.reminderBlock.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function downloadPdf() {
    try {
      await getAndDownload(`/api/finance/invoices/${invoice.id}/pdf`, `${invoice.number ?? "Rechnung"}.pdf`);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("invoices.pdfFailed"), "error");
    }
  }

  const address = invoice.recipient;
  // Verrechnung (1.19 P8): Rechnung aus Projekt-Leistungen, Beilage «Stundennachweis»
  const fromBilling = invoice.lines.some((line) => line.billing_key);
  const hasTimesheet = invoice.lines.some((line) => line.billing_source === "time");
  const billingNotice: { title?: string; message: string; reBill?: boolean } | null = !fromBilling
    ? null
    : status === "cancelled"
      ? { title: t("invoices.billing.cancelledTitle"), message: t("invoices.billing.cancelledReleased"), reBill: true }
      : status === "credited"
        ? { title: t("invoices.billing.creditedTitle"), message: t("invoices.billing.creditedStays") }
        : { message: invoice.project_title
            ? t("invoices.billing.fromProjectShort", { title: invoice.project_title })
            : t("invoices.billing.fromProjectShortHidden") };

  async function downloadTimesheet() {
    try {
      await getAndDownload(`/api/finance/invoices/${invoice.id}/timesheet.pdf`, `${t("invoices.billing.timesheetFile")}-${invoice.number ?? "Rechnung"}.pdf`);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("invoices.pdfFailed"), "error");
    }
  }

  return (
    <div className="invoice-detail">
      <div className="invoice-detail-topbar">
        <button type="button" className="button-ghost" onClick={onBack}>
          {t("invoices.back")}
        </button>
        <div className="invoice-detail-actions">
          {canPdf ? (
            <button type="button" className="button-secondary" onClick={downloadPdf}>
              {t("invoices.downloadPdf")}
            </button>
          ) : null}
          {hasTimesheet ? (
            <button type="button" className="button-secondary" onClick={() => void downloadTimesheet()} data-help-id="finances.invoices.timesheet_pdf">
              {t("invoices.billing.timesheetDownload")}
            </button>
          ) : null}
          {canWrite && canEdit ? (
            <button type="button" className="button-secondary" onClick={() => onEdit(invoice)}>
              {t("invoices.edit")}
            </button>
          ) : null}
          {canWrite && canSend ? (
            <button type="button" className="button-secondary" onClick={send} disabled={busy} data-help-id="finances.invoices.send">
              {t("invoices.send")}
            </button>
          ) : null}
          {canWrite && canPay && !invoice.reminder_block_reason ? (
            <button type="button" className="button-secondary" disabled={busy}
              onClick={() => { setBlockReason(""); setBlockUntil(""); setModal("block"); }}>
              {t("invoices.reminderBlock.open")}
            </button>
          ) : null}
          {canWrite && canWaive ? (
            <button type="button" className="button-secondary" onClick={() => void waiveFees()} disabled={busy}>
              {t("invoices.fees.waive")}
            </button>
          ) : null}
          {canWrite && canCredit ? (
            <button type="button" className="button-secondary" onClick={openCredit} disabled={busy}>
              {t("invoices.credit")}
            </button>
          ) : null}
          {canWrite && invoice.write_off_allowed ? (
            <button type="button" className="button-secondary" onClick={() => void writeOff()} disabled={busy} data-help-id="finances.invoices.write_off">
              {t("invoices.writeOff.open")}
            </button>
          ) : null}
          {canWrite && status === "written_off" ? (
            <button type="button" className="button-secondary" onClick={() => void reverseWriteOff()} disabled={busy}>
              {t("invoices.writeOff.reverse")}
            </button>
          ) : null}
          {canWrite && canCancel ? (
            <button type="button" className="button-danger" onClick={() => setModal("cancel")} disabled={busy}>
              {t("invoices.cancelInvoice")}
            </button>
          ) : null}
          {canWrite && canPay ? (
            <button type="button" className="button-primary" onClick={openPay} disabled={busy} data-help-id="finances.invoices.pay">
              {t("invoices.markPaid")}
            </button>
          ) : null}
          {canWrite && canIssue ? (
            <button type="button" className="button-primary" onClick={issue} disabled={busy} data-help-id="finances.invoices.issue">
              {t("invoices.issue")}
            </button>
          ) : null}
        </div>
      </div>

      {billingNotice ? (
        <StatusBanner
          tone="info"
          title={billingNotice.title}
          message={billingNotice.message}
          actions={billingNotice.reBill && invoice.project_id ? (
            <a className="button-secondary" href={`/projects/${invoice.project_id}`}>{t("invoices.billing.rebill")}</a>
          ) : undefined}
        />
      ) : null}

      <section className="panel">
        <div className="invoice-detail-head">
          <div>
            <h2 className="section-title">{invoice.number ?? t("invoices.draftLabel")}</h2>
            <InvoiceStatusBadge status={status} overdue={overdue} />
          </div>
          <div className="invoice-detail-tiles">
            <StatTile label={t("invoices.total")} value={money(invoice.total_rappen)} />
            {fees ? <StatTile label={t("invoices.fees.tile")} value={money(fees)} /> : null}
            <StatTile label={t("invoices.paid")} value={money(invoice.paid_rappen + feesPaid - writtenOff)} />
            {writtenOff ? <StatTile label={t("invoices.writeOff.tile")} value={money(writtenOff)} /> : null}
            <StatTile label={t("invoices.open")} value={money(invoice.open_rappen)} />
          </div>
        </div>

        {creditSuggestions.length > 0 && canPay ? (
          <StatusBanner
            tone="info"
            title={t("credits.bannerTitle", { amount: money(creditTotal) })}
            message={t("credits.bannerBody")}
            testId="invoice-credit-banner"
            actions={canWrite ? (
              <button type="button" className="button-secondary" disabled={busy} onClick={() => void applyCredit()} data-help-id="finances.invoices.apply_credit">
                {t("credits.apply")}
              </button>
            ) : null}
          />
        ) : null}
        {writeOffBlocked ? (
          <StatusBanner tone="error" title={t("invoices.writeOff.blockedTitle")} message={writeOffBlocked}
            actions={canWrite ? (
              <button type="button" className="button-secondary" disabled={busy} onClick={() => { setWriteOffDate(""); setModal("writeOffDate"); }}>
                {t("invoices.writeOff.pickDate")}
              </button>
            ) : undefined} />
        ) : null}
        {invoice.reminder_block_reason ? (
          <StatusBanner
            tone="warning"
            title={invoice.reminder_block_until
              ? t("invoices.reminderBlock.activeUntil", { reason: invoice.reminder_block_reason, date: formatDate(invoice.reminder_block_until) })
              : t("invoices.reminderBlock.active", { reason: invoice.reminder_block_reason })}
            message={t("invoices.reminderBlock.activeHint")}
            actions={canWrite ? (
              <button type="button" className="button-secondary" disabled={busy} onClick={() => void clearBlock()}>{t("invoices.reminderBlock.clear")}</button>
            ) : undefined}
          />
        ) : null}
        {invoice.partner_reminder_block_reason ? (
          <StatusBanner
            tone="info"
            title={t("invoices.reminderBlock.viaPartnerTitle", { name: invoice.recipient.name })}
            message={t("invoices.reminderBlock.viaPartnerHint", { reason: invoice.partner_reminder_block_reason })}
            actions={invoice.recipient_partner_id ? (
              <Link className="button-secondary" href={`/partners/${invoice.recipient_partner_id}` as Route}>{t("invoices.reminderBlock.openPayer")}</Link>
            ) : undefined}
          />
        ) : null}
        <div className="invoice-detail-grid">
          <div>
            <h3 className="invoice-detail-subtitle">{t("invoices.recipient")}</h3>
            {invoice.recipient_address_visible ? (
              <address className="invoice-address-block">
                {address.name}
                {address.street || address.town ? (
                  <>
                    <br />
                    {[address.street, address.building_number].filter(Boolean).join(" ")}
                    <br />
                    {[address.postal_code, address.town].filter(Boolean).join(" ")}
                    {address.country && address.country !== "CH" ? `, ${address.country}` : ""}
                  </>
                ) : null}
              </address>
            ) : (
              <p className="muted">{address.name || t("invoices.addressHidden")}</p>
            )}
            {invoice.subject_name ? (
              <p className="invoice-detail-subject">{t("invoices.subjectLine", { name: invoice.subject_name })}</p>
            ) : null}
            {invoice.recipient_partner_id ? (
              <Link className="invoice-detail-partner-link" href={`/partners/${invoice.recipient_partner_id}` as Route}>{t("invoices.openPartner")}</Link>
            ) : null}
            {status !== "draft" ? <p className="field-help">{t("invoices.recipientFrozen")}</p> : null}
          </div>
          <div>
            <h3 className="invoice-detail-subtitle">{t("invoices.details")}</h3>
            <dl className="invoice-detail-meta">
              <div>
                <dt>{t("invoices.issueDate")}</dt>
                <dd className="num">{invoice.issue_date ? formatDate(invoice.issue_date) : "–"}</dd>
              </div>
              <div>
                <dt>{t("invoices.dueDate")}</dt>
                <dd className="num">{invoice.due_date ? formatDate(invoice.due_date) : "–"}</dd>
              </div>
              {invoice.service_date ? (
                <div>
                  <dt>{t("invoices.serviceDate")}</dt>
                  <dd className="num">{formatDate(invoice.service_date)}</dd>
                </div>
              ) : null}
              <div>
                <dt>{t("invoices.reference")}</dt>
                <dd className="num">{invoice.reference ?? "–"}</dd>
              </div>
              <div>
                <dt>{t("invoices.creditorAccount")}</dt>
                <dd className="num">{invoice.account || "–"}</dd>
              </div>
            </dl>
          </div>
        </div>

        {invoice.message ? <p className="invoice-detail-message">{invoice.message}</p> : null}

        <h3 className="invoice-detail-subtitle">{t("invoices.positions")}</h3>
        <DataTable
          columns={[
            t("invoices.lineDescription"),
            { key: "qty", label: t("invoices.colQuantity"), numeric: true },
            { key: "unit", label: t("invoices.colUnitPrice"), numeric: true },
            ...(vat ? [{ key: "vat", label: t("invoices.vat.colRate"), numeric: true }] : []),
            { key: "amount", label: vat ? t("invoices.vat.colNetAmount") : t("invoices.colAmount"), numeric: true },
          ]}
          emptyMessage={t("invoices.noLines")}
        >
          {invoice.lines.map((line) => (
            <tr key={line.id}>
              <td>{line.description}</td>
              <td className="num num-end">{line.quantity}</td>
              <td className="num num-end">{money(line.unit_rappen)}</td>
              {vat ? <td className="num num-end">{line.vat_rate_bp != null ? `${ratePercent(line.vat_rate_bp)} %` : "–"}</td> : null}
              <td className="num num-end">{money(line.amount_rappen)}</td>
            </tr>
          ))}
          {vat ? (
            <>
              <tr>
                <td colSpan={4}>{t("invoices.vat.netTotal")}</td>
                <td className="num num-end">{money(vat.net_rappen)}</td>
              </tr>
              {vat.groups.map((group) => (
                <tr key={group.rate_bp ?? "none"}>
                  <td colSpan={4}>
                    {group.rate_bp === null
                      ? t("invoices.vat.withoutVatAmount")
                      : t("invoices.vat.groupLine", { rate: ratePercent(group.rate_bp), net: money(group.net_rappen) })}
                  </td>
                  <td className="num num-end">{money(group.rate_bp === null ? group.net_rappen : group.vat_rappen)}</td>
                </tr>
              ))}
              {vat.payable_rounding_rappen ? (
                <tr>
                  <td colSpan={4}>{t("invoices.vat.payableRounding")}</td>
                  <td className="num num-end">{money(vat.payable_rounding_rappen)}</td>
                </tr>
              ) : null}
            </>
          ) : invoice.payable_rounding_rappen ? (
            // Ohne MWST (1.19): Rundung auf 5 Rappen
            <tr>
              <td colSpan={3}>{t("invoices.vat.payableRounding")}</td>
              <td className="num num-end">{money(invoice.payable_rounding_rappen)}</td>
            </tr>
          ) : null}
          <tr className="finance-report-total">
            <td colSpan={vat ? 4 : 3}>{vat ? t("invoices.vat.grossTotal") : t("invoices.total")}</td>
            <td className="num num-end">{money(invoice.total_rappen)}</td>
          </tr>
        </DataTable>
        {vat ? <p className="field-help">{t("invoices.vat.numberOnInvoice", { number: vat.vat_number })}</p> : null}

        <h3 className="invoice-detail-subtitle">{t("invoices.history")}</h3>
        {invoice.payments.length === 0 && invoice.deliveries.length === 0 && (invoice.fees ?? []).length === 0 ? (
          <p className="muted">{t("invoices.noHistory")}</p>
        ) : (
          <ul className="invoice-history">
            {invoice.deliveries.map((delivery) => (
              <li key={`d-${delivery.id}`} className="invoice-history-item">
                <span className="invoice-history-when num">{formatDateTime(delivery.created_at, locale)}</span>
                <span>
                  {t(`invoices.channel.${delivery.channel}`, { address: delivery.to_address })} · {t(`invoices.deliveryStatus.${delivery.status}`)}
                  {delivery.error_code ? ` (${delivery.error_code})` : ""}
                </span>
              </li>
            ))}
            {(invoice.fees ?? []).map((fee) => (
              <li key={`f-${fee.id}`} className="invoice-history-item">
                <span className="invoice-history-when num">{formatDate(fee.fee_on)}</span>
                <span>
                  {fee.kind === "charge"
                    ? t("invoices.fees.historyCharge", { amount: money(fee.amount_rappen), level: fee.level ?? 0 })
                    : t("invoices.fees.historyWaiver", { amount: money(-fee.amount_rappen) })}
                  {fee.reason ? ` – ${fee.reason}` : ""}
                </span>
              </li>
            ))}
            {invoice.payments.map((payment) => (
              <li key={`p-${payment.id}`} className="invoice-history-item">
                <span className="invoice-history-when num">{formatDate(payment.paid_on)}</span>
                <span>
                  {payment.source === "credit"
                    ? t("invoices.historyCredit", { amount: money(payment.amount_rappen) })
                    : payment.source === "write_off"
                      ? t(payment.amount_rappen + (payment.fee_rappen ?? 0) >= 0 ? "invoices.writeOff.history" : "invoices.writeOff.historyReversed",
                        { amount: money(Math.abs(payment.amount_rappen + (payment.fee_rappen ?? 0))) })
                      : t(payment.source === "credit_balance" ? "credits.historyApplied" : "invoices.historyPayment",
                        { amount: money(payment.amount_rappen + (payment.fee_rappen ?? 0)) })}
                  {payment.fee_rappen && payment.source !== "write_off" ? ` (${t("invoices.fees.historyFeePart", { amount: money(payment.fee_rappen) })})` : ""}
                  {payment.note ? ` – ${payment.note}` : ""}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>

      {reasonDialog}
      <Modal open={modal === "block"} size="s" title={t("invoices.reminderBlock.title")}
        description={[invoice.number, invoice.recipient.name].filter(Boolean).join(" · ")} onClose={() => setModal("none")}
        footer={<div className="modal-actions">
          <button type="button" className="button-ghost" onClick={() => setModal("none")}>{t("invoices.reminderBlock.cancel")}</button>
          <button type="button" className="button-primary" disabled={busy || !blockReason.trim()} onClick={() => void saveBlock()}>{t("invoices.reminderBlock.save")}</button>
        </div>}>
        <div className="grid">
          <p className="field-help">{t("invoices.reminderBlock.help")}</p>
          <label className="field-stack">
            <span className="field-label">{t("invoices.reminderBlock.reason")}</span>
            <input value={blockReason} maxLength={200} required aria-required="true" onChange={(e) => setBlockReason(e.target.value)} autoFocus />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("invoices.reminderBlock.until")}</span>
            <DateInput value={blockUntil} onChange={setBlockUntil} />
            <span className="field-help">{t("invoices.reminderBlock.untilHelp")}</span>
          </label>
        </div>
      </Modal>
      <Modal open={modal === "writeOffDate"} size="s" title={t("invoices.writeOff.pickDateTitle")} onClose={() => setModal("none")}
        footer={<div className="modal-actions">
          <button type="button" className="button-ghost" onClick={() => setModal("none")}>{t("invoices.reminderBlock.cancel")}</button>
          <button type="button" className="button-danger" disabled={busy || !writeOffDate} onClick={() => { setModal("none"); void writeOff(writeOffDate); }}>
            {t("invoices.writeOff.open")}
          </button>
        </div>}>
        <label className="field-stack">
          <span className="field-label">{t("invoices.writeOff.date")}</span>
          <DateInput value={writeOffDate} onChange={setWriteOffDate} />
          <span className="field-help">{t("invoices.writeOff.dateHelp")}</span>
        </label>
      </Modal>
      <Modal open={modal === "pay"} title={t("invoices.markPaid")} onClose={() => setModal("none")}>
        <div className="field-stack-group">
          <label className="field-stack">
            <span className="field-label">{t("invoices.paymentAmount", { currency })}</span>
            <input inputMode="decimal" value={payAmount} onChange={(e) => setPayAmount(e.target.value)} placeholder="0.00" />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("invoices.paymentDate")}</span>
            <DateInput value={payDate} onChange={setPayDate} max={todayIso()} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("invoices.paymentAccount")}</span>
            <SearchableSelect
              options={moneyAccounts}
              getId={(account) => account.id}
              getLabel={(account) => account.name}
              value={payAccount}
              onChange={(account) => setPayAccount(account?.id ?? null)}
              placeholder={t("invoices.paymentAccountPlaceholder")}
            />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("invoices.paymentNote")}</span>
            <input value={payNote} onChange={(e) => setPayNote(e.target.value)} maxLength={200} />
          </label>
        </div>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={() => setModal("none")}>
            {t("invoices.cancel")}
          </button>
          <button type="button" className="button-primary" onClick={submitPayment} disabled={busy || parseAmountInput(payAmount) === null || !payAccount}>
            {t("invoices.savePayment")}
          </button>
        </div>
      </Modal>

      <Modal open={modal === "credit"} title={t("invoices.credit")} onClose={() => setModal("none")}>
        <div className="field-stack-group">
          <label className="field-stack">
            <span className="field-label">{t("invoices.creditAmount", { currency })}</span>
            <input inputMode="decimal" value={creditAmount} onChange={(e) => setCreditAmount(e.target.value)} placeholder="0.00" />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("invoices.creditDate")}</span>
            <DateInput value={creditDate} onChange={setCreditDate} min={invoice.issue_date ?? undefined} max={todayIso()} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("invoices.reason")}</span>
            <input value={creditReason} onChange={(e) => setCreditReason(e.target.value)} maxLength={200} />
          </label>
        </div>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={() => setModal("none")}>
            {t("invoices.cancel")}
          </button>
          <button type="button" className="button-primary" onClick={submitCredit} disabled={busy || parseAmountInput(creditAmount) === null || creditReason.trim() === ""}>
            {t("invoices.saveCredit")}
          </button>
        </div>
      </Modal>

      <Modal open={modal === "cancel"} title={t("invoices.cancelInvoice")} onClose={() => setModal("none")}>
        <div className="field-stack-group">
          <label className="field-stack">
            <span className="field-label">{t("invoices.reason")}</span>
            <input value={cancelReason} onChange={(e) => setCancelReason(e.target.value)} maxLength={200} />
          </label>
        </div>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={() => setModal("none")}>
            {t("invoices.cancel")}
          </button>
          <button type="button" className="button-danger" onClick={submitCancel} disabled={busy || cancelReason.trim() === ""}>
            {t("invoices.confirmCancel")}
          </button>
        </div>
      </Modal>
      <Modal open={modal === "send"} size="m" title={t("invoices.sendDialog.title")}
        description={[invoice.number, invoice.recipient.name].filter(Boolean).join(" · ")} onClose={() => setModal("none")}
        footer={<>
          <button type="button" className="button-ghost" onClick={() => setModal("none")}>{t("invoices.sendDialog.cancel")}</button>
          <button type="button" className="button-primary" disabled={busy} onClick={submitSend}>{t("invoices.send")}</button>
        </>}>
        <div className="field-stack">
          <LockedField label={t("invoices.sendDialog.to")} value={t("invoices.sendDialog.toValue", { name: invoice.recipient.name })} reasonId="invoice-send-to-hint" />
          <span className="field-help" id="invoice-send-to-hint">{t("invoices.sendDialog.toHint")}</span>
          <fieldset className="invoice-fieldset">
            <legend className="field-label">{t("invoices.sendDialog.attachments")}</legend>
            <label className="checkbox-row">
              <input type="checkbox" checked disabled />
              <span>{t("invoices.sendDialog.invoicePdf")}</span>
            </label>
            <label className="checkbox-row">
              <input type="checkbox" checked={sendTimesheet} onChange={(e) => { setSendTimesheet(e.target.checked); if (!e.target.checked) setSendPersons(false); }} />
              <span>{t("invoices.sendDialog.timesheet")}</span>
            </label>
            <label className="checkbox-row">
              <input type="checkbox" checked={sendPersons} disabled={!sendTimesheet} onChange={(e) => setSendPersons(e.target.checked)} />
              <span>{t("invoices.sendDialog.persons")}</span>
            </label>
          </fieldset>
        </div>
      </Modal>
    </div>
  );
}
