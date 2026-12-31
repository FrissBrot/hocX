"use client";

import "@/app/styles/invoices.css";

import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { DataTable } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { StatusBanner } from "@/components/ui/status-banner";
import { InvoiceStatusBadge } from "@/components/finances/invoice-status";
import { getAndDownload } from "@/lib/download";
import { useToast } from "@/contexts/toast-context";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { MyInvoice } from "@/types/api";
import { isDueDatePassed } from "@/lib/invoices/overdue";

function isOverdue(invoice: MyInvoice): boolean {
  if (!invoice.due_date || invoice.open_rappen == null || invoice.open_rappen <= 0) return false;
  if (invoice.status !== "issued" && invoice.status !== "partially_paid") return false;
  return isDueDatePassed(invoice.due_date);
}

function useMoney() {
  const locale = useLocale();
  return (rp: number | null | undefined, currency: string) => (rp == null ? "–" : formatMoney(rp / 100, currency, locale, { currencyFirst: true }));
}

function useDownload() {
  const t = useTranslations("finances");
  const showToast = useToast();
  return async (invoice: MyInvoice) => {
    try {
      await getAndDownload(`/api/me/invoices/${invoice.id}/pdf`, `${invoice.number ?? "Rechnung"}.pdf`);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("invoices.pdfFailed"), "error");
    }
  };
}

/** Zustände ohne eigene Liste (Mockup Nr. 57): Ladefehler mit «Nochmals laden», ganz leer mit Erklärung. */
function MyInvoicesState({ failed, empty }: { failed: boolean; empty: boolean }) {
  const t = useTranslations("finances");
  const router = useRouter();
  if (failed) {
    return (
      <StatusBanner
        tone="error"
        title={t("myInvoices.loadErrorTitle")}
        message={t("myInvoices.loadErrorBody")}
        actions={<button type="button" className="button-secondary" onClick={() => router.refresh()}>{t("myInvoices.reload")}</button>}
        testId="my-invoices-error"
      />
    );
  }
  if (empty) return <EmptyState title={t("myInvoices.emptyTitle")} description={t("myInvoices.emptyDescription")} />;
  return null;
}

/** Bezeichnung einer Rechnung (Titel des Beitragslaufs oder erste Position), sonst die Nummer. */
function InvoiceLabel({ invoice }: { invoice: MyInvoice }) {
  if (!invoice.label) return <span className="num">{invoice.number ?? "–"}</span>;
  return (
    <span className="my-invoice-label">
      <strong>{invoice.label}</strong>
      {invoice.number ? <span className="muted num">{invoice.number}</span> : null}
    </span>
  );
}

/** «Meine Rechnungen» als Tabelle (Desktop): eigene Rechnungen zuerst (Bezeichnung, Status, Betrag,
 * Fälligkeit, QR-Rechnung als PDF), darunter «Wird für dich bezahlt». Gibt es nur fremdbezahlte, steht der
 * Abschnitt allein (Mockup Nr. 57). */
export function MyInvoicesTable({ invoices: all, failed = false }: { invoices: MyInvoice[]; failed?: boolean }) {
  const t = useTranslations("finances");
  const money = useMoney();
  const download = useDownload();
  const invoices = all.filter((invoice) => !invoice.concerns_only);
  const paidFor = all.filter((invoice) => invoice.concerns_only);
  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("myInvoices.title")}</h1>
          <p className="muted">{t("myInvoices.lead")}</p>
        </div>
      </div>
      <MyInvoicesState failed={failed} empty={!failed && all.length === 0} />
      {invoices.length ? <DataTable
        columns={[
          t("invoices.colNumber"),
          t("invoices.colStatus"),
          { key: "total", label: t("invoices.colTotal"), numeric: true },
          { key: "open", label: t("invoices.colOpen"), numeric: true },
          t("invoices.colDue"),
          t("myInvoices.colPaidOn"),
          t("myInvoices.colPdf"),
        ]}
        emptyMessage={t("myInvoices.empty")}
      >
        {invoices.map((invoice) => (
          <tr key={invoice.id}>
            <td>
              <InvoiceLabel invoice={invoice} />
            </td>
            <td>
              <InvoiceStatusBadge status={invoice.status} overdue={isOverdue(invoice)} />
            </td>
            <td className="num num-end">{money(invoice.total_rappen, invoice.currency)}</td>
            <td className="num num-end">{money(invoice.open_rappen, invoice.currency)}</td>
            <td className="num">{invoice.due_date ? formatDate(invoice.due_date) : "–"}</td>
            <td className="num">{invoice.paid_on ? formatDate(invoice.paid_on) : "–"}</td>
            <td>
              {invoice.concerns_only ? (
                "–"
              ) : (
                <button type="button" className="button-secondary button-ghost" onClick={() => download(invoice)}>
                  {t("myInvoices.downloadPdf")}
                </button>
              )}
            </td>
          </tr>
        ))}
      </DataTable> : null}
      <PaidForSection invoices={paidFor} />
    </div>
  );
}

/** «Meine Rechnungen» als Karten (Smartphone). */
export function MyInvoicesCards({ invoices: all, failed = false }: { invoices: MyInvoice[]; failed?: boolean }) {
  const t = useTranslations("finances");
  const money = useMoney();
  const download = useDownload();
  const invoices = all.filter((invoice) => !invoice.concerns_only);
  const paidFor = all.filter((invoice) => invoice.concerns_only);
  return (
    <div className="grid">
      <div className="page-header">
        <h1 className="page-title">{t("myInvoices.title")}</h1>
      </div>
      <MyInvoicesState failed={failed} empty={!failed && all.length === 0} />
      {invoices.length === 0 ? null : (
        <ul className="my-invoices-cards">
          {invoices.map((invoice) => (
            <li key={invoice.id} className="card my-invoice-card">
              <div className="my-invoice-card-head">
                <InvoiceLabel invoice={invoice} />
                <InvoiceStatusBadge status={invoice.status} overdue={isOverdue(invoice)} />
              </div>
              {invoice.concerns_only ? (
                <p className="muted">{t("myInvoices.payerInvoiceHint")}</p>
              ) : (
                <dl className="my-invoice-card-meta">
                  <div>
                    <dt>{t("invoices.colTotal")}</dt>
                    <dd className="num">{money(invoice.total_rappen, invoice.currency)}</dd>
                  </div>
                  <div>
                    <dt>{t("invoices.colOpen")}</dt>
                    <dd className="num">{money(invoice.open_rappen, invoice.currency)}</dd>
                  </div>
                  <div>
                    <dt>{t("invoices.colDue")}</dt>
                    <dd className="num">{invoice.due_date ? formatDate(invoice.due_date) : "–"}</dd>
                  </div>
                  {invoice.paid_on ? (
                    <div>
                      <dt>{t("myInvoices.colPaidOn")}</dt>
                      <dd className="num">{formatDate(invoice.paid_on)}</dd>
                    </div>
                  ) : null}
                </dl>
              )}
              {invoice.concerns_only ? null : (
                <button type="button" className="button-secondary" onClick={() => download(invoice)}>
                  {t("myInvoices.downloadPdf")}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      <PaidForSection invoices={paidFor} />
    </div>
  );
}

/** «Wird für dich bezahlt» (1.19, Brief Nr. 57, Entscheid E3 a): Rechnungen, die eine zahlende Person
 * (z. B. die Eltern) erhält. Nur der Stand offen/bezahlt - kein Betrag, kein PDF, kein Name des Zahlers. */
function PaidForSection({ invoices }: { invoices: MyInvoice[] }) {
  const t = useTranslations("finances");
  if (invoices.length === 0) return null;
  return (
    <section className="card my-invoices-paid-for" aria-labelledby="my-invoices-paid-for-title" data-testid="my-invoices-paid-for">
      <h2 id="my-invoices-paid-for-title" className="my-invoices-paid-for-title">{t("myInvoices.paidForTitle")}</h2>
      <ul className="my-invoices-paid-for-list">
        {invoices.map((invoice) => (
          <li key={invoice.id}>
            <span>{invoice.label ?? (invoice.issue_date ? t("myInvoices.paidForItem", { date: formatDate(invoice.issue_date) }) : t("myInvoices.payerInvoice"))}</span>
            <InvoiceStatusBadge status={invoice.status} overdue={false} />
          </li>
        ))}
      </ul>
      <p className="muted">{t("myInvoices.paidForHint")}</p>
    </section>
  );
}
