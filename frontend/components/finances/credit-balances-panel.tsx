"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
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
    try {
      const data = await browserApiFetch<CreditBalanceList>(bk("/api/finance/credit-balances"));
      if (data) {
        setCredits(data.credits);
        setOpenSum(data.open_rappen);
      }
    } catch (error) {
      showToast(financeErrorMessage(error, t, "credits.loadFailed"), "error");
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
      confirmLabel: t("credits.keep"),
    });
    if (!reason) return;
    void run(`/api/finance/credit-balances/${credit.id}/keep`, { reason }, "credits.kept");
  }

  return (
    <section className="panel">
      <p className="muted">{t("credits.lead", { amount: money(openSum) })}</p>
      <DataTable
        columns={[
          t("credits.colPayer"),
          t("credits.colInvoice"),
          { key: "amount", label: t("credits.colAmount"), numeric: true },
          t("credits.colDate"),
          t("credits.colStatus"),
          "",
        ]}
        emptyMessage={loading ? t("credits.loading") : t("credits.empty")}
      >
        {credits.map((c) => (
          <tr key={c.id}>
            <td>{c.payer_name || "–"}</td>
            <td>{c.source_invoice_number ?? "–"}</td>
            <td className="num num-end">{money(c.amount_rappen)}</td>
            <td className="num">{formatTimestampDate(c.created_at)}</td>
            <td>
              <Badge variant={c.status === "open" ? "info" : "warning"}>{t(`credits.status.${c.status}`)}</Badge>
              {c.status === "open" && c.suggested_invoices.length > 0 ? (
                <> <Badge variant="success">{t("credits.suggestionBadge", { count: c.suggested_invoices.length })}</Badge></>
              ) : null}
            </td>
            <td className="num-end">
              {canWrite && c.status === "open" ? (
                <>
                  <button type="button" className="button-secondary button-ghost" disabled={busy || c.suggested_invoices.length === 0}
                    onClick={() => openApply(c)}>{t("credits.apply")}</button>
                  <button type="button" className="button-secondary button-ghost" disabled={busy || !c.refund_possible}
                    onClick={() => openRefund(c)}>{t("credits.refund")}</button>
                  <button type="button" className="button-secondary button-ghost" disabled={busy} onClick={() => void keep(c)}>{t("credits.keep")}</button>
                </>
              ) : null}
              {canWrite && c.status === "refund_pending" ? (
                <button type="button" className="button-secondary button-ghost" disabled={busy}
                  onClick={() => void run(`/api/finance/credit-balances/${c.id}/refund/cancel`, {}, "credits.refundCancelled")}>
                  {t("credits.refundCancel")}
                </button>
              ) : null}
            </td>
          </tr>
        ))}
      </DataTable>

      <Modal open={dialog !== null} title={dialog?.kind === "refund" ? t("credits.refundTitle") : t("credits.applyTitle")}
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
                <span className="field-label">{t("credits.invoice")}</span>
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
                {orders.length === 0 ? <span className="field-help">{t("credits.noOrder")}</span> : null}
              </label>
            )}
          </div>
        ) : null}
      </Modal>
      {reasonDialog}
    </section>
  );
}
