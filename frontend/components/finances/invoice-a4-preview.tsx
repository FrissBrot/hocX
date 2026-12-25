"use client";

import { useLocale, useTranslations } from "next-intl";

import { formatDate, formatMoney } from "@/lib/utils/format";

/** Eine Position für die A4-Vorschau (Beträge in Rappen, Ganzzahl). */
export type A4Line = {
  key: string;
  description: string;
  quantity: number;
  amountRappen: number | null;
};

export type A4Address = {
  name: string;
  line1: string;
  line2: string;
};

/**
 * A4-Vorschau einer Rechnung (Rechnungs-Editor v2, F4): Briefteil + Schweizer QR-Zahlteil,
 * nach demselben Aufbau wie das gerenderte Rechnungs-PDF (``documents/invoice_pdf``), aber als
 * HTML-Vorschau. Im Entwurf stehen Nummer/Referenz/QR als «wird beim Ausstellen …»; der echte
 * QR-Code entsteht serverseitig erst beim Ausstellen (keine Scheindaten im Zahlteil).
 */
export function InvoiceA4Preview({
  watermark,
  creditor,
  creditorIban,
  creditorEmail,
  creditorBank,
  debtor,
  debtorPlaceholder,
  number,
  dateIso,
  dueIso,
  subject,
  reference,
  referencePlaceholder,
  currency,
  totalRappen,
  roundingRappen = 0,
  lines,
  hasIban,
}: {
  watermark?: string | null;
  creditor: A4Address;
  creditorIban: string;
  creditorEmail?: string;
  creditorBank?: string;
  debtor: A4Address | null;
  debtorPlaceholder?: string;
  number: string;
  dateIso: string | null;
  dueIso: string | null;
  subject: string;
  reference: string;
  referencePlaceholder: boolean;
  currency: string;
  /** Total (bei MWST brutto vom Server); null = noch nicht berechnet (Anzeige «–»). */
  totalRappen: number | null;
  /** Rundung des Zahlbetrags auf 5 Rappen (1.19); 0 = keine Zeile. */
  roundingRappen?: number;
  lines: A4Line[];
  hasIban: boolean;
}) {
  const t = useTranslations("finances.invoices");
  const locale = useLocale();
  const money = (rp: number | null) => (rp == null ? "–" : formatMoney(rp / 100, currency, locale, { currencyFirst: true }));
  // 0.00 ist kein gültiger QR-Betrag: Vorschau zeigt «–» statt eines Zahlteils mit 0.00 (1.19)
  const amountDisplay = totalRappen == null || totalRappen <= 0 ? "–" : (totalRappen / 100).toFixed(2);
  const initials = (creditor.name || "")
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() ?? "")
    .join("");

  const debtorBlock = (compact: boolean) =>
    debtor ? (
      <>
        <strong>{debtor.name}</strong>
        {debtor.line1 ? (
          <>
            <br />
            {debtor.line1}
          </>
        ) : null}
        {debtor.line2 ? (
          <>
            <br />
            {debtor.line2}
          </>
        ) : null}
        {!debtor.line1 && !debtor.line2 && debtorPlaceholder ? (
          <>
            <br />
            <span className="invoice-a4-muted">{debtorPlaceholder}</span>
          </>
        ) : null}
      </>
    ) : (
      <span className={compact ? "invoice-a4-muted" : undefined}>{debtorPlaceholder ?? t("a4.payableByEmpty")}</span>
    );

  return (
    <div className="invoice-a4" aria-label={t("a4.a4Aria")}>
      {watermark ? (
        <span className="invoice-a4-watermark" aria-hidden="true">
          {watermark}
        </span>
      ) : null}

      <div className="invoice-a4-letter">
        <div className="invoice-a4-sender">
          <span className="invoice-a4-logo" aria-hidden="true">
            {initials}
          </span>
          <span className="invoice-a4-sender-name">
            {creditor.name}
            <br />
            <span className="invoice-a4-muted">{t("a4.senderRole")}</span>
          </span>
        </div>

        <div className="invoice-a4-address">
          <span className="invoice-a4-return">
            {[creditor.name, creditor.line1, creditor.line2].filter(Boolean).join(", ")}
          </span>
          <div className="invoice-a4-recipient">{debtorBlock(false)}</div>
        </div>

        <h3 className="invoice-a4-title">{t("a4.letterTitle")}</h3>
        <dl className="invoice-a4-meta">
          <div>
            <dt>{t("colNumber")}</dt>
            <dd>{number}</dd>
          </div>
          <div>
            <dt>{t("issueDate")}</dt>
            <dd>{dateIso ? formatDate(dateIso) : "–"}</dd>
          </div>
          <div>
            <dt>{t("dueDate")}</dt>
            <dd>{dueIso ? formatDate(dueIso) : "–"}</dd>
          </div>
          {subject ? (
            <div>
              <dt>{t("message")}</dt>
              <dd>{subject}</dd>
            </div>
          ) : null}
        </dl>

        <table className="invoice-a4-table">
          <thead>
            <tr>
              <th>{t("lineDescription")}</th>
              <th className="num num-end">{t("colQuantity")}</th>
              <th className="num num-end">{t("colAmount")}</th>
            </tr>
          </thead>
          <tbody>
            {lines.map((line) => (
              <tr key={line.key}>
                <td>{line.description || <span className="invoice-a4-muted">{t("previewLinePlaceholder")}</span>}</td>
                <td className="num num-end">{line.quantity}</td>
                <td className="num num-end">{money(line.amountRappen)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            {roundingRappen ? (
              <tr>
                <td colSpan={2}>{t("vat.payableRounding")}</td>
                <td className="num num-end">{money(roundingRappen)}</td>
              </tr>
            ) : null}
            <tr>
              <td colSpan={2}>{t("total")}</td>
              <td className="num num-end">{money(totalRappen)}</td>
            </tr>
          </tfoot>
        </table>

        <p className="invoice-a4-closing">
          {dueIso ? t("a4.closingDue", { date: formatDate(dueIso) }) : t("a4.closing")}
        </p>
        <p className="invoice-a4-footer invoice-a4-muted">
          {[creditor.name, creditorEmail, creditorBank, hasIban ? creditorIban : t("a4.ibanMissingShort")]
            .filter(Boolean)
            .join(" · ")}
        </p>
      </div>

      {/* Schweizer QR-Zahlteil (Empfangsschein + Zahlteil), Aufbau nach Swiss Payment Standards */}
      <div className="invoice-a4-slip">
        <div className="invoice-a4-receipt">
          <h4 className="invoice-a4-slip-title">{t("a4.receipt")}</h4>
          <div className="invoice-a4-slip-section">
            <span className="invoice-a4-slip-label">{t("a4.accountPayableTo")}</span>
            <span>{hasIban ? creditorIban : "—"}</span>
            <span>{creditor.name}</span>
            {creditor.line1 ? <span>{creditor.line1}</span> : null}
            {creditor.line2 ? <span>{creditor.line2}</span> : null}
          </div>
          <div className="invoice-a4-slip-section">
            <span className="invoice-a4-slip-label">{t("a4.reference")}</span>
            <span className={referencePlaceholder ? "invoice-a4-muted" : undefined}>{reference}</span>
          </div>
          <div className="invoice-a4-slip-section">
            <span className="invoice-a4-slip-label">{t("a4.payableBy")}</span>
            <span className="invoice-a4-slip-debtor">{debtorBlock(true)}</span>
          </div>
          <div className="invoice-a4-slip-amount">
            <span>
              <span className="invoice-a4-slip-label">{t("a4.currency")}</span>
              {currency}
            </span>
            <span>
              <span className="invoice-a4-slip-label">{t("a4.amount")}</span>
              {amountDisplay}
            </span>
          </div>
        </div>

        <div className="invoice-a4-payment">
          <h4 className="invoice-a4-slip-title">{t("a4.paymentPart")}</h4>
          <div className="invoice-a4-qr">
            {hasIban ? (
              <div className="invoice-a4-qr-box" role="img" aria-label={t("a4.qrAssigned")}>
                <span className="invoice-a4-qr-cross" aria-hidden="true">
                  +
                </span>
                <span className="invoice-a4-qr-note">{t("a4.qrAssigned")}</span>
              </div>
            ) : (
              <div className="invoice-a4-qr-box invoice-a4-qr-box-empty">
                <span className="invoice-a4-qr-note">{t("a4.qrNoIban")}</span>
              </div>
            )}
            <div className="invoice-a4-slip-amount">
              <span>
                <span className="invoice-a4-slip-label">{t("a4.currency")}</span>
                {currency}
              </span>
              <span>
                <span className="invoice-a4-slip-label">{t("a4.amount")}</span>
                {amountDisplay}
              </span>
            </div>
          </div>
          <div className="invoice-a4-payment-info">
            <div className="invoice-a4-slip-section">
              <span className="invoice-a4-slip-label">{t("a4.accountPayableTo")}</span>
              <span>{hasIban ? creditorIban : "—"}</span>
              <span>{creditor.name}</span>
              {creditor.line1 ? <span>{creditor.line1}</span> : null}
              {creditor.line2 ? <span>{creditor.line2}</span> : null}
            </div>
            <div className="invoice-a4-slip-section">
              <span className="invoice-a4-slip-label">{t("a4.reference")}</span>
              <span className={referencePlaceholder ? "invoice-a4-muted" : undefined}>{reference}</span>
            </div>
            {subject ? (
              <div className="invoice-a4-slip-section">
                <span className="invoice-a4-slip-label">{t("a4.additionalInfo")}</span>
                <span>{subject}</span>
              </div>
            ) : null}
            <div className="invoice-a4-slip-section">
              <span className="invoice-a4-slip-label">{t("a4.payableBy")}</span>
              <span className="invoice-a4-slip-debtor">{debtorBlock(true)}</span>
            </div>
          </div>
        </div>
      </div>
      <p className="invoice-a4-spec invoice-a4-muted">{t("a4.spec")}</p>
    </div>
  );
}
