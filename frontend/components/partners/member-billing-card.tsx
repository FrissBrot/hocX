"use client";

import "@/app/styles/partners.css";

import type { Route } from "next";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { LoadState } from "@/components/ui/load-state";
import { Skeleton } from "@/components/ui/skeleton";
import { browserApiFetch } from "@/lib/api/client";
import { isDueDatePassed } from "@/lib/invoices/overdue";
import { formatDate } from "@/lib/utils/format";

import { PayerLinksCard } from "./payer-links-card";
import { PartnerCard, useMoney } from "./partner-ui";

type MemberInvoice = {
  id: string;
  book_id: string | null;
  number: string | null;
  label: string | null;
  status: string;
  currency: string;
  total_rappen: number;
  open_rappen: number;
  issue_date: string | null;
  due_date: string | null;
  paid_on: string | null;
  to_payer: boolean;
  payer_name: string | null;
};
type MemberInvoiceList = { items: MemberInvoice[]; open_rappen: number; currency: string };

function FeeIcon() {
  return (
    <svg width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d="M7 3.5h7l4 4v13H7zM14 3.5v4h4M10 12h5M10 15.5h5" />
    </svg>
  );
}

function invoiceHref(row: MemberInvoice): Route {
  const params = new URLSearchParams({ invoice: row.id });
  if (row.book_id) params.set("book", row.book_id);
  return `/finances/invoices?${params.toString()}` as Route;
}

function isOverdue(row: MemberInvoice): boolean {
  return row.open_rappen > 0 && (row.status === "issued" || row.status === "partially_paid") && Boolean(row.due_date) && isDueDatePassed(row.due_date as string);
}

/** Beiträge eines Mitglieds (Mockup Nr. 96): auch die an seinen Zahler gestellten, neuste zuerst, mit Status
 * (bezahlt am, offen, überfällig) und unten der offenen Summe. */
function MemberInvoices({ memberId }: { memberId: string }) {
  const t = useTranslations("partners");
  const money = useMoney();
  const [data, setData] = useState<MemberInvoiceList | null>(null);
  const [failed, setFailed] = useState(false);

  const load = useCallback(async () => {
    setFailed(false);
    try { setData(await browserApiFetch<MemberInvoiceList>(`/api/finance/members/${encodeURIComponent(memberId)}/invoices`)); } catch { setFailed(true); }
  }, [memberId]);
  useEffect(() => { void load(); }, [load]);

  if (failed) return <LoadState failed onRetry={() => void load()} />;
  if (data === null) {
    return (
      <div className="partners-skeleton" aria-busy="true" aria-label={t("form.loading")}>
        <Skeleton variant="line" /><Skeleton variant="line" /><Skeleton variant="line" />
      </div>
    );
  }
  if (data.items.length === 0) {
    return <EmptyState title={t("billing.emptyTitle")} description={t("billing.emptyDescription")} />;
  }
  return (
    <>
      <ul className="partner-rows" data-testid="person-fee-invoices">
        {data.items.map((row) => {
          const overdue = isOverdue(row);
          return (
            <li key={row.id} className="partner-row">
              <span className="partner-contact-main">
                <strong>{row.label ?? row.number ?? t("invoices.draft")}</strong>
                <span className="partner-name-sub">
                  {row.number ? <Link href={invoiceHref(row)} className="partner-link num">{row.number}</Link> : null}
                  {row.to_payer ? ` · ${row.payer_name ? t("billing.toPayerName", { name: row.payer_name }) : t("billing.toPayer")}` : null}
                </span>
              </span>
              <span className="partner-row-main">
                <span className="num">{money(row.total_rappen, row.currency)}</span>
                <Badge variant={overdue ? "danger" : row.status === "paid" ? "success" : row.open_rappen > 0 ? "warning" : "neutral"}>
                  {overdue ? t("invoices.overdue") : t(`billing.status.${row.status}`)}
                </Badge>
                {row.status === "paid" && row.paid_on ? <span className="muted num">{t("billing.paidOn", { date: formatDate(row.paid_on) })}</span> : null}
                {overdue && row.due_date ? <span className="muted num">{t("invoices.due", { date: formatDate(row.due_date) })}</span> : null}
              </span>
            </li>
          );
        })}
      </ul>
      <p className="partner-figure">
        <span className="muted">{t("billing.openTotal")}</span>
        <span className="num">{money(data.open_rappen, data.currency)}</span>
      </p>
    </>
  );
}

/** Karte «Beiträge und Rechnungen» der Personenseite (Mockups Nr. 55 und 96): oben wer die Rechnungen erhält
 * (mit «Zahler ändern»), darunter die Beiträge. Ohne Finanzrecht fehlt die Karte ganz (die Seite entscheidet). */
export function MemberBillingCard({ member, payerRead, payerWrite }: {
  member: { id: string; name: string };
  /** finances.read + partners.read: Zahler-Zeile */
  payerRead: boolean;
  payerWrite: boolean;
}) {
  const t = useTranslations("partners");
  if (payerRead) {
    return (
      <PayerLinksCard member={member} canWrite={payerWrite} title={t("billing.title")}>
        <MemberInvoices memberId={member.id} />
      </PayerLinksCard>
    );
  }
  return (
    <PartnerCard id="person-billing" icon={<FeeIcon />} title={t("billing.title")} testId="person-billing">
      <MemberInvoices memberId={member.id} />
    </PartnerCard>
  );
}
