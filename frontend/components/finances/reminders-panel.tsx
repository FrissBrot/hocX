"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import type { Route } from "next";
import { useTranslations } from "next-intl";

import { financeErrorMessage } from "@/components/finances/finance-errors";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { getAndDownload, postAndDownload } from "@/lib/download";
import { stageBadgeVariant } from "@/lib/finances/reminder-stages";
import { swissTodayIso } from "@/lib/submissions/outstanding";
import { formatDate } from "@/lib/utils/format";
import type { InvoiceReminder, ReminderListResponse, SendRemindersResult } from "@/types/api";

/** Tage seit Fälligkeit (Schweizer Kalendertag), nie negativ. */
export function daysOverdue(dueIso: string | null | undefined, todayIso: string): number {
  if (!dueIso) return 0;
  const due = Date.UTC(Number(dueIso.slice(0, 4)), Number(dueIso.slice(5, 7)) - 1, Number(dueIso.slice(8, 10)));
  const today = Date.UTC(Number(todayIso.slice(0, 4)), Number(todayIso.slice(5, 7)) - 1, Number(todayIso.slice(8, 10)));
  return Math.max(0, Math.round((today - due) / 86_400_000));
}

/**
 * Reiter «Erinnerungen» in /finances/invoices (F6, 1.18; 1.19 Design Nr. 111): Vorschläge des Jobs ``finance_reminders``
 * je Mahnstufe. Die Kasse sendet ausgewählte oder alle per E-Mail (Rückfrage, weil Gebühren auf die Rechnung kommen),
 * druckt die Briefe für Empfänger ohne E-Mail und hält per Post Versendetes fest. Gesperrte Rechnungen (Mahnsperre)
 * sind nicht wählbar. Alle Abrufe im aktiven Buch (`bk`).
 */
export function RemindersPanel({ bk, money, canWrite }: {
  bk: (path: string) => string;
  money: (rp: number | null | undefined) => string;
  canWrite: boolean;
}) {
  const t = useTranslations("finances");
  const showToast = useToast();
  const [reminders, setReminders] = useState<InvoiceReminder[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  // Rückfrage vor dem Versand (Liste der Vorschläge) und Ergebnis danach
  const [confirmIds, setConfirmIds] = useState<string[] | null>(null);
  const [result, setResult] = useState<SendRemindersResult | null>(null);
  const today = swissTodayIso();

  async function load() {
    setLoading(true);
    setFailed(false);
    try {
      const data = await browserApiFetch<ReminderListResponse>(bk("/api/finance/invoices/reminders"));
      if (data) {
        setReminders(data.reminders.filter((r) => r.status === "proposed"));
        setSelected(new Set());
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

  const selectable = useMemo(() => reminders.filter((r) => !r.blocked), [reminders]);
  // Briefe für Empfänger ohne E-Mail (Sammel-PDF); gesperrte nie
  const postRows = useMemo(() => selectable.filter((r) => r.has_email === false), [selectable]);
  const allSelected = selectable.length > 0 && selectable.every((r) => selected.has(r.id));

  function toggle(id: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleAll() {
    setSelected(allSelected ? new Set() : new Set(selectable.map((r) => r.id)));
  }

  async function send(ids: string[]) {
    if (ids.length === 0) return;
    setBusy(true);
    try {
      const sent = await browserApiFetch<SendRemindersResult>(bk("/api/finance/invoices/reminders/send"), {
        method: "POST", body: JSON.stringify({ ids }),
      });
      setConfirmIds(null);
      setResult(sent ?? { sent: 0, skipped: 0 });
      await load();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "reminders.sendFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  // Empfänger ohne E-Mail (1.19 M-a): per Post versendet -> neue Frist, die nächste Stufe wird möglich
  async function markSent(id: string) {
    setBusy(true);
    try {
      await browserApiFetch(bk(`/api/finance/invoices/reminders/${id}/mark-sent`), { method: "POST" });
      showToast(t("reminders.markedSent"), "success");
      await load();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "reminders.markSentFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  // Sammel-PDF für den Briefversand (1.19 M-b): Erinnerungen an Empfänger ohne E-Mail
  async function printForPost(ids: string[]) {
    if (ids.length === 0) return;
    setBusy(true);
    try {
      await postAndDownload(bk("/api/finance/invoices/reminders/post-print"), { ids }, "Mahnungen.pdf");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "reminders.printFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function cancel(id: string) {
    setBusy(true);
    try {
      await browserApiFetch(bk(`/api/finance/invoices/reminders/${id}/cancel`), { method: "POST" });
      await load();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "reminders.cancelFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  function downloadLetter(id: string) {
    void getAndDownload(bk(`/api/finance/invoices/reminders/${id}/pdf`), "Mahnung.pdf")
      .catch((error) => showToast(financeErrorMessage(error, t, "reminders.printFailed"), "error"));
  }

  const stageLabel = (r: InvoiceReminder) => (r.kind ? t(`bank.stageKind.${r.kind}`) : t("reminders.levelLabel", { level: r.level }));
  const settingsHref = (() => {
    const href = bk("/finances/bank");
    return `${href}${href.includes("?") ? "&" : "?"}settings=reminders`;
  })();
  const confirmRows = confirmIds ? reminders.filter((r) => confirmIds.includes(r.id)) : [];
  const confirmWithFee = confirmRows.filter((r) => (r.fee_rappen ?? 0) > 0).length;
  const skippedText = (result?.skipped_items ?? [])
    .map((item) => t("reminders.skippedItem", { name: item.recipient_name || item.invoice_number || "–", reason: t(`reminders.skipReason.${item.reason}`) }))
    .join(", ");
  const selectedIds = [...selected];

  const toolbarActions = canWrite && reminders.length > 0 ? (
    <>
      <button type="button" className="button-secondary" disabled={busy || postRows.length === 0} onClick={() => void printForPost(postRows.map((r) => r.id))}>
        {t("reminders.printForPost", { count: postRows.length })}
      </button>
      <button type="button" className="button-secondary" disabled={busy || selectable.length === 0} onClick={() => setConfirmIds(selectable.map((r) => r.id))} data-help-id="finances.reminders.send_all">
        {t("reminders.sendAll", { count: selectable.length })}
      </button>
      <button type="button" className="button-primary" disabled={busy || selectedIds.length === 0} onClick={() => setConfirmIds(selectedIds)}>
        {t("reminders.sendSelected", { count: selectedIds.length })}
      </button>
    </>
  ) : undefined;

  let body;
  if (loading && reminders.length === 0) {
    body = (
      <div className="reminders-loading" aria-label={t("reminders.loading")} aria-busy="true">
        <Skeleton variant="block" />
        <Skeleton variant="block" />
        <Skeleton variant="block" />
      </div>
    );
  } else if (failed) {
    body = <LoadState failed onRetry={() => void load()} />;
  } else if (reminders.length === 0) {
    body = (
      <EmptyState
        title={t("reminders.emptyTitle")}
        description={t("reminders.emptyHint")}
        actions={canWrite ? <Link className="button-secondary" href={settingsHref as Route}>{t("reminders.openSettings")}</Link> : undefined}
      />
    );
  } else {
    body = (
      <DataTable
        className="reminders-table"
        columns={[
          {
            key: "select", label: t("reminders.selectAll"),
            header: canWrite ? (
              <input type="checkbox" checked={allSelected} disabled={selectable.length === 0} onChange={toggleAll} aria-label={t("reminders.selectAll")} />
            ) : <span className="visually-hidden">{t("reminders.selectAll")}</span>,
          },
          t("reminders.colNumber"),
          t("reminders.colRecipient"),
          { key: "open", label: t("reminders.colOpen"), numeric: true },
          t("reminders.colDue"),
          t("reminders.colLevel"),
          t("reminders.colMode"),
          { key: "actions", label: t("reminders.colActions") },
        ]}
      >
        {reminders.map((r) => (
          <tr key={r.id} className={r.blocked ? "reminders-row-blocked" : undefined}>
            <td className="reminders-cell-select">
              {canWrite ? (
                <input type="checkbox" checked={selected.has(r.id)} disabled={r.blocked} onChange={() => toggle(r.id)}
                  aria-label={t("reminders.selectAria", { number: r.invoice_number ?? "" })} />
              ) : null}
            </td>
            <td className="num reminders-cell-number">{r.invoice_number ?? "–"}</td>
            <td className="reminders-cell-recipient">
              <span className="reminders-recipient">{r.recipient_name}</span>
              {r.has_email === false ? <span className="field-help">{t("reminders.byPost")}</span> : null}
            </td>
            <td className="num num-end reminders-cell-open">{money(r.open_rappen)}</td>
            <td className="num reminders-cell-due">
              <span>{r.due_date ? formatDate(r.due_date) : "–"}</span>
              {r.due_date ? <span className="field-help">{t("reminders.overdueSince", { days: daysOverdue(r.due_date, today) })}</span> : null}
            </td>
            <td className="reminders-cell-stage">
              <span className="reminders-badges">
                {r.blocked ? (
                  <span title={r.block_reason ? t("reminders.blockedTooltip", { reason: r.block_reason }) : undefined}>
                    <Badge variant="neutral">{t("reminders.blockedBadge")}</Badge>
                    {r.block_reason ? <span className="visually-hidden">{t("reminders.blockedTooltip", { reason: r.block_reason })}</span> : null}
                  </span>
                ) : (
                  <Badge variant={stageBadgeVariant(r.kind)}>{stageLabel(r)}</Badge>
                )}
                {r.fee_rappen && !r.blocked ? <Badge variant="neutral">{t("reminders.feeBadge", { amount: money(r.fee_rappen) })}</Badge> : null}
              </span>
            </td>
            <td className="reminders-cell-mode">{t(`reminders.mode.${r.mode}`)}</td>
            <td className="num-end reminders-cell-actions">
              {canWrite ? (
                <span className="reminders-actions">
                  <button type="button" className="button-secondary" disabled={busy || r.blocked} onClick={() => downloadLetter(r.id)}>
                    {t("reminders.letter")}
                  </button>
                  <ActionMenu
                    ariaLabel={t("reminders.moreActions", { number: r.invoice_number ?? "" })}
                    items={[
                      { label: t("reminders.letter"), onClick: () => downloadLetter(r.id), disabled: busy || r.blocked },
                      { label: t("reminders.markSent"), onClick: () => void markSent(r.id), disabled: busy || r.blocked },
                      { label: t("reminders.cancel"), onClick: () => void cancel(r.id), disabled: busy, danger: true, separatorBefore: true },
                    ]}
                  />
                </span>
              ) : null}
            </td>
          </tr>
        ))}
      </DataTable>
    );
  }

  return (
    <section className="panel reminders-panel">
      <DataToolbar title={t("reminders.title")} description={t("reminders.lead")} actions={toolbarActions} />
      {result ? (
        <StatusBanner
          tone="success"
          title={t("reminders.sentResult", { sent: result.sent, skipped: result.skipped })}
          message={skippedText ? t("reminders.skippedList", { list: skippedText }) : ""}
          actions={canWrite && postRows.length > 0 && (result.skipped_items ?? []).some((i) => i.reason === "no_email") ? (
            <button type="button" className="button-secondary" disabled={busy} onClick={() => void printForPost(postRows.map((r) => r.id))}>
              {t("reminders.printForPost", { count: postRows.length })}
            </button>
          ) : undefined}
        />
      ) : null}
      {body}
      {canWrite && selectedIds.length > 0 ? (
        <div className="reminders-mobile-bar">
          <button type="button" className="button-primary" disabled={busy} onClick={() => setConfirmIds(selectedIds)}>
            {t("reminders.sendSelected", { count: selectedIds.length })}
          </button>
        </div>
      ) : null}

      {confirmIds ? (
        <Modal
          open
          size="m"
          title={t("reminders.confirmTitle", { count: confirmRows.length })}
          description={confirmWithFee > 0 ? t("reminders.confirmWithFee", { count: confirmWithFee }) : undefined}
          onClose={() => setConfirmIds(null)}
          footer={(
            <>
              <button type="button" className="button-ghost" onClick={() => setConfirmIds(null)}>{t("reminders.confirmCancel")}</button>
              <button type="button" className="button-primary" disabled={busy || confirmRows.length === 0} onClick={() => void send(confirmRows.map((r) => r.id))}>
                {t("reminders.confirmSend", { count: confirmRows.length })}
              </button>
            </>
          )}
        >
          <ul className="reminders-confirm-list">
            {confirmRows.map((r) => (
              <li key={r.id} className="reminders-confirm-item">
                <span className="reminders-confirm-main">
                  <strong>{r.recipient_name}</strong>
                  <span className="field-help">{r.has_email === false ? t("reminders.channelPost") : t("reminders.channelEmail")}</span>
                </span>
                <span className="reminders-badges">
                  <Badge variant={stageBadgeVariant(r.kind)}>{stageLabel(r)}</Badge>
                  {r.fee_rappen ? <Badge variant="neutral">{t("reminders.feeBadge", { amount: money(r.fee_rappen) })}</Badge> : null}
                </span>
              </li>
            ))}
          </ul>
          <p className="field-help">{t("reminders.confirmDeadlineNote")}</p>
        </Modal>
      ) : null}
    </section>
  );
}
