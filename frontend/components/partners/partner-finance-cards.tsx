"use client";

import type { Route } from "next";
import Link from "next/link";
import { useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DateInput } from "@/components/ui/date-input";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";

import type { PartnerSummary } from "./partner-types";
import { PartnerCard, useMoney, usePartnerError } from "./partner-ui";

type Finance = NonNullable<PartnerSummary["finance"]>;
const SHOWN = 3;

function CardIcon({ path }: { path: string }) {
  return (
    <svg width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d={path} />
    </svg>
  );
}

const INVOICE_ICON = "M7 3.5h7l4 4v13H7zM14 3.5v4h4M10 12h5M10 15.5h5";
const CREDIT_ICON = "M4 7h16v10H4zM4 10.5h16M8 14h3";
const BLOCK_ICON = "M12 4a8 8 0 100 16 8 8 0 000-16zM6.5 6.5l11 11";

function invoiceHref(row: Finance["invoices"][number]): string {
  const params = new URLSearchParams({ invoice: row.id });
  if (row.book_id) params.set("book", row.book_id);
  return `/finances/invoices?${params.toString()}`;
}

function isOverdue(row: Finance["invoices"][number], today: string): boolean {
  const due = row.due_date ?? "";
  const pastDue = due !== "" && Math.sign(due.localeCompare(today)) === -1;
  return Boolean(row.open_rappen) && row.status !== "draft" && pastDue;
}

/** Karte bzw. Reiter «Rechnungen» (Mockup Nr. 52, nur mit Finanzrecht): Nummer, Datum und Fälligkeit, Betrag,
 * Status (überfällig hervorgehoben) über alle Bücher; Klick öffnet die Rechnung in der Kasse. In der Übersicht
 * die ersten drei mit «Alle n anzeigen» (wechselt in den Reiter), im Reiter alle. */
export function PartnerInvoicesCard({ finance, full = false, onShowAll }: { finance: Finance; full?: boolean; onShowAll?: () => void }) {
  const t = useTranslations("partners");
  const tStatus = useTranslations("finances.invoices.status");
  const money = useMoney();
  const [all, setAll] = useState(full);
  const today = new Date().toISOString().slice(0, 10);
  const rows = all ? finance.invoices : finance.invoices.slice(0, SHOWN);
  const more = finance.invoice_total > rows.length;
  return (
    <PartnerCard
      id={full ? "partner-invoices-all" : "partner-invoices"}
      icon={<CardIcon path={INVOICE_ICON} />}
      title={t("invoices.title")}
      testId="partner-invoices"
      actions={!full && more ? (
        <button type="button" className="button-ghost" onClick={() => (onShowAll ? onShowAll() : setAll(true))}>
          {t("invoices.showAll", { count: finance.invoice_total })}
        </button>
      ) : null}
    >
      {finance.invoice_total === 0 ? (
        <p className="muted">{t("invoices.empty")}</p>
      ) : (
        <>
          <p className="partner-figure">
            <span className="num">{money(finance.open_rappen, finance.currency)}</span>
            <span className="muted">{t("invoices.openSummary", { count: finance.open_count })}</span>
          </p>
          <ul className="partner-rows">
            {rows.map((row) => {
              const overdue = isOverdue(row, today);
              return (
                <li key={row.id} className="partner-row">
                  <span className="partner-contact-main">
                    <Link href={invoiceHref(row) as Route} className="partner-link num">{row.number ?? t("invoices.draft")}</Link>
                    <span className="partner-name-sub num">
                      {row.issue_date ? formatDate(row.issue_date) : null}
                      {row.issue_date && row.due_date && row.open_rappen > 0 ? " · " : null}
                      {row.due_date && row.open_rappen > 0 ? t("invoices.due", { date: formatDate(row.due_date) }) : null}
                      {row.book_name ? ` · ${row.book_name}` : null}
                    </span>
                  </span>
                  <span className="partner-row-main">
                    <span className="num">{money(row.total_rappen, row.currency)}</span>
                    <Badge variant={overdue ? "danger" : row.status === "paid" ? "success" : row.status === "draft" ? "neutral" : row.open_rappen > 0 ? "info" : "neutral"}>
                      {overdue ? t("invoices.overdue") : tStatus(row.status)}
                    </Badge>
                  </span>
                </li>
              );
            })}
          </ul>
          {full && finance.invoice_total > finance.invoices.length ? (
            <p className="field-help">{t("invoices.moreInFinance", { shown: finance.invoices.length, total: finance.invoice_total })}</p>
          ) : null}
        </>
      )}
    </PartnerCard>
  );
}

/** Karte «Guthaben» (Ü1-Ü5): offene Guthaben aus Überzahlungen; verrechnen/zurückzahlen in der Kasse. */
export function PartnerCreditsCard({ finance }: { finance: Finance }) {
  const t = useTranslations("partners");
  const money = useMoney();
  if (finance.credits.length === 0) return null;
  return (
    <PartnerCard id="partner-credits" icon={<CardIcon path={CREDIT_ICON} />} title={t("credits.title")} testId="partner-credits">
      <p className="partner-figure">
        <span className="num">{money(finance.credit_rappen, finance.currency)}</span>
        <span className="muted">{t("credits.lead", { count: finance.credits.length })}</span>
      </p>
      <ul className="partner-rows">
        {finance.credits.map((credit) => (
          <li key={credit.id} className="partner-row">
            <span className="partner-row-main">
              <Badge variant={credit.status === "refund_pending" ? "info" : "warning"}>{t(`credits.status.${credit.status === "refund_pending" ? "refund_pending" : "open"}`)}</Badge>
              <span className="muted num">{formatDate(credit.created_at)}</span>
              {credit.book_name ? <span className="muted">{credit.book_name}</span> : null}
            </span>
            <span className="num">{money(credit.amount_rappen, finance.currency)}</span>
          </li>
        ))}
      </ul>
      <Link href={`/finances/invoices${finance.credits[0]?.book_id ? `?book=${finance.credits[0].book_id}` : ""}` as Route} className="partner-link">
        {t("credits.manage")}
      </Link>
    </PartnerCard>
  );
}

/** Karte «Mahnsperre» (Entscheid M6 C, Backend PR 721): keine Erinnerungen/Mahnungen an diesen Zahler, mit
 * Grund und optional bis und mit Datum. Setzen/Aufheben mit finances.manage + partners.manage. */
export function PartnerReminderBlockCard({ partnerId, finance, canWrite, onChanged }: {
  partnerId: string;
  finance: Finance;
  canWrite: boolean;
  onChanged: (reason: string | null, until: string | null) => void;
}) {
  const t = useTranslations("partners");
  const errorText = usePartnerError();
  const showToast = useToast();
  const [editing, setEditing] = useState(false);
  const [reason, setReason] = useState("");
  const [until, setUntil] = useState("");
  const [busy, setBusy] = useState(false);
  const path = `/api/finance/partners/${encodeURIComponent(partnerId)}/reminder-block`;
  const active = finance.reminder_block_reason;

  async function save() {
    setBusy(true);
    try {
      const saved = await browserApiFetch<{ reason: string | null; until: string | null }>(path, {
        method: "PUT", body: JSON.stringify({ reason: reason.trim(), until: until || null }),
      });
      showToast(t("reminderBlock.saved"), "success");
      setEditing(false);
      onChanged(saved.reason, saved.until);
    } catch (err) {
      showToast(errorText(err), "error");
    } finally {
      setBusy(false);
    }
  }

  async function clear() {
    setBusy(true);
    try {
      await browserApiFetch(path, { method: "DELETE" });
      showToast(t("reminderBlock.cleared"), "success");
      onChanged(null, null);
    } catch (err) {
      showToast(errorText(err), "error");
    } finally {
      setBusy(false);
    }
  }

  const actions = canWrite && !editing ? (
    active ? (
      <button type="button" className="button-secondary button-ghost" disabled={busy} onClick={() => void clear()}>{t("reminderBlock.clear")}</button>
    ) : (
      <button type="button" className="button-secondary button-ghost" onClick={() => { setReason(""); setUntil(""); setEditing(true); }} data-help-id="partners.reminder_block">
        {t("reminderBlock.set")}
      </button>
    )
  ) : null;

  return (
    <PartnerCard id="partner-reminder-block" icon={<CardIcon path={BLOCK_ICON} />} title={t("reminderBlock.title")} actions={actions} editing={editing} testId="partner-reminder-block">
      {active ? (
        <StatusBanner tone="info" message={finance.reminder_block_until
          ? t("reminderBlock.activeUntil", { reason: active, date: formatDate(finance.reminder_block_until) })
          : t("reminderBlock.active", { reason: active })} />
      ) : !editing ? (
        <p className="muted">{t("reminderBlock.none")}</p>
      ) : null}
      {editing ? (
        <form className="pp-form" onSubmit={(event) => { event.preventDefault(); void save(); }}>
          <label className="field-stack">
            <span className="field-label">{t("reminderBlock.reason")}</span>
            <input value={reason} maxLength={200} required onChange={(event) => setReason(event.target.value)} />
            <span className="field-help">{t("reminderBlock.reasonHelp")}</span>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("reminderBlock.until")}</span>
            <DateInput value={until} onChange={setUntil} min={new Date().toISOString().slice(0, 10)} />
            <span className="field-help">{t("reminderBlock.untilHelp")}</span>
          </label>
          <div className="pp-form-actions">
            <button type="button" className="button-ghost" onClick={() => setEditing(false)}>{t("form.cancel")}</button>
            <button type="submit" className="button-primary" disabled={busy || !reason.trim()} data-testid="partner-reminder-block-save">{t("reminderBlock.save")}</button>
          </div>
        </form>
      ) : (
        <p className="pp-foot"><span>{t("reminderBlock.hint")}</span></p>
      )}
    </PartnerCard>
  );
}
