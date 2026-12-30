"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import Link from "next/link";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusBanner } from "@/components/ui/status-banner";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useReasonDialog } from "@/components/ui/reason-dialog";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { browserApiFetch } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";
import { formatDate, formatTimestampDate } from "@/lib/utils/format";
import type { CreditBalance, CreditBalanceList, PaymentOrderListItem, PaymentOrderListResponse } from "@/types/api";

type Dialog = { kind: "apply" | "refund"; credit: CreditBalance } | null;

/**
 * Reiter «Guthaben» in /finances/invoices (1.19 Ü1-Ü5): offene Guthaben aus Überzahlungen und zur Rückzahlung
 * vorgesehene. Die Kasse entscheidet je Guthaben sichtbar: mit einer offenen Rechnung desselben Zahlers verrechnen
 * (Vorschlag), über einen Zahlungsauftrag zurückzahlen oder als Einnahme behalten. Alle Abrufe im aktiven Buch (`bk`).
 */
export function CreditBalancesPanel({ bk, money, canWrite }: {
  bk: (path: string) => string;
  money: (rp: number | null | undefined) => string;
  canWrite: boolean;
}) {
  const t = useTranslations("finances");
  const showToast = useToast();
  const { requestReason, dialog: reasonDialog } = useReasonDialog();
  const [credits, setCredits] = useState<CreditBalance[]>([]);
  const [openSum, setOpenSum] = useState(0);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [targetId, setTargetId] = useState<string | null>(null);
  const [orders, setOrders] = useState<PaymentOrderListItem[]>([]);

  async function load() {
    setLoading(true);
    setFailed(false);
    try {
      const data = await browserApiFetch<CreditBalanceList>(bk("/api/finance/credit-balances"));
      if (data) {
        setCredits(data.credits);
        setOpenSum(data.open_rappen);
      }
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function run(path: string, body: object, successKey: string) {
    setBusy(true);
    try {
      await browserApiFetch(bk(path), { method: "POST", body: JSON.stringify(body), stepUpDescription: t("credits.stepUp") });
      showToast(t(successKey), "success");
      setDialog(null);
      await load();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "credits.actionFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  function openApply(credit: CreditBalance) {
    setTargetId(credit.suggested_invoices[0]?.id ?? null);
    setDialog({ kind: "apply", credit });
  }

  function openRefund(credit: CreditBalance) {
    setTargetId(null);
    setDialog({ kind: "refund", credit });
    browserApiFetch<PaymentOrderListResponse>(bk("/api/finance/payment-orders"))
      .then((data) => setOrders((data?.orders ?? []).filter((o) => o.status === "draft")))
      .catch(() => setOrders([]));
  }

  async function keep(credit: CreditBalance) {
    const reason = await requestReason({
      title: t("credits.keepTitle"),
      description: t("credits.keepDescription", { amount: money(credit.amount_rappen) }),
      confirmLabel: t("credits.keepConfirm"),
    });
    if (!reason) return;
    void run(`/api/finance/credit-balances/${credit.id}/keep`, { reason }, "credits.kept");
  }

  const [failed, setFailed] = useState(false);

  function menuItems(c: CreditBalance) {
    if (!canWrite || c.status !== "open") return [];
    return [
      { label: t("credits.refund"), onClick: () => openRefund(c), disabled: !c.refund_possible },
      { label: t("credits.keep"), onClick: () => void keep(c) },
    ];
  }

  return (
    <section className="panel credits-panel">
      <div className="credits-head">
        <p className="muted">{t("credits.leadShort")}</p>
        <strong className="num" data-testid="credits-open-sum">{t("credits.openSum", { amount: money(openSum) })}</strong>
      </div>
      {failed ? (
        <StatusBanner
          tone="error"
          title={t("credits.loadErrorTitle")}
          message={t("credits.loadErrorBody")}
          actions={<button type="button" className="button-secondary" onClick={() => void load()}>{t("credits.retry")}</button>}
          testId="credits-load-error"
        />
      ) : loading && credits.length === 0 ? (
        <div className="credits-skeleton" aria-busy="true" aria-label={t("credits.loading")}>
          <Skeleton variant="block" /><Skeleton variant="block" /><Skeleton variant="block" />
        </div>
      ) : credits.length === 0 ? (
        <EmptyState title={t("credits.emptyTitle")} description={t("credits.emptyDescription")} />
      ) : (
      <DataTable
        columns={[
          t("credits.colPayer"),
          t("credits.colInvoice"),
          { key: "amount", label: t("credits.colAmount"), numeric: true },
          t("credits.colDate"),
          t("credits.colStatus"),
          t("credits.colAction"),
          { key: "menu", label: t("credits.colMenu"), header: <span className="visually-hidden">{t("credits.colMenu")}</span> },
        ]}
        emptyMessage={t("credits.empty")}
      >
        {credits.map((c) => (
          <tr key={c.id}>
            <td>
              <span className="credits-payer">
                <strong>{c.payer_name || "–"}</strong>
                {c.status === "open" && c.suggested_invoices.length > 0 ? (
                  <span className="muted">{t("credits.suggestionBadge", { count: c.suggested_invoices.length })}</span>
                ) : null}
              </span>
            </td>
            <td className="num">{c.source_invoice_number ?? "–"}</td>
            <td className="num num-end">{money(c.amount_rappen)}</td>
            <td className="num">{formatTimestampDate(c.created_at)}</td>
            <td>
              <Badge variant={c.status === "open" ? "warning" : c.status === "refund_pending" ? "info" : c.status === "applied" ? "success" : "neutral"}>
                {t(`credits.status.${c.status}`)}
              </Badge>
            </td>
            <td>
              {canWrite && c.status === "open" && c.suggested_invoices.length > 0 ? (
                <button type="button" className="button-secondary" disabled={busy} onClick={() => openApply(c)}>{t("credits.applyShort")}</button>
              ) : null}
              {canWrite && c.status === "refund_pending" ? (
                <button type="button" className="button-secondary" disabled={busy}
                  onClick={() => void run(`/api/finance/credit-balances/${c.id}/refund/cancel`, {}, "credits.refundCancelled")}>
                  {t("credits.refundCancelShort")}
                </button>
              ) : null}
              {c.status === "applied" && c.applied_invoice_number ? <span className="num">{c.applied_invoice_number}</span> : null}
            </td>
            <td className="table-actions">
              {menuItems(c).length ? (
                <ActionMenu ariaLabel={t("credits.menuFor", { name: c.payer_name || "–" })} items={menuItems(c)} />
              ) : null}
            </td>
          </tr>
        ))}
      </DataTable>
      )}

      <Modal open={dialog !== null} title={dialog?.kind === "refund" ? t("credits.refundTitle") : t("credits.applyTitle")}
        description={dialog ? t("credits.dialogLead", { name: dialog.credit.payer_name || "–", amount: money(dialog.credit.amount_rappen) }) : undefined}
        onClose={() => setDialog(null)}
        footer={<div className="modal-actions">
          <button type="button" className="button-ghost" onClick={() => setDialog(null)}>{t("credits.cancel")}</button>
          <button type="button" className="button-primary" disabled={busy || !targetId || !dialog}
            onClick={() => dialog && targetId && void run(
              `/api/finance/credit-balances/${dialog.credit.id}/${dialog.kind}`,
              dialog.kind === "apply" ? { invoice_id: targetId } : { order_id: targetId },
              dialog.kind === "apply" ? "credits.applied" : "credits.refundPlanned",
            )}>
            {dialog?.kind === "refund" ? t("credits.refund") : t("credits.apply")}
          </button>
        </div>}>
        {dialog ? (
          <div className="grid">
            <p className="field-help">
              {dialog.kind === "apply"
                ? t("credits.applyHelp", { amount: money(dialog.credit.amount_rappen) })
                : t("credits.refundHelp", { amount: money(dialog.credit.amount_rappen) })}
            </p>
            {dialog.kind === "apply" ? (
              <label className="field-stack">
                <span className="field-label">{t("credits.invoice")} <span aria-hidden="true">*</span></span>
                <SearchableSelect<CreditBalance["suggested_invoices"][number], string>
                  options={dialog.credit.suggested_invoices}
                  getId={(i) => i.id}
                  getLabel={(i) => `${i.number ?? "–"} · ${money(i.open_rappen)}`}
                  value={targetId}
                  onChange={(i) => setTargetId(i?.id ?? null)}
                />
              </label>
            ) : (
              <label className="field-stack">
                <span className="field-label">{t("credits.order")}</span>
                <SearchableSelect<PaymentOrderListItem, string>
                  options={orders}
                  getId={(o) => o.id}
                  getLabel={(o) => o.title}
                  value={targetId}
                  onChange={(o) => setTargetId(o?.id ?? null)}
                  placeholder={t("credits.orderPlaceholder")}
                />
                {orders.length === 0 ? (
                  <span className="field-help">
                    {t("credits.noOrderShort")}{" "}
                    <Link href="/finances/payment-orders" className="finance-link-button">{t("credits.createOrder")}</Link>
                  </span>
                ) : null}
              </label>
            )}
            {dialog.kind === "refund" ? <StatusBanner tone="info" title={t("credits.stepUpTitle")} message={t("credits.stepUp")} /> : null}
          </div>
        ) : null}
      </Modal>
      {reasonDialog}
    </section>
  );
}
