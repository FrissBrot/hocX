"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { browserApiFetch } from "@/lib/api/client";
import { getAndDownload, postAndDownload } from "@/lib/download";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { useToast } from "@/contexts/toast-context";
import { formatDate } from "@/lib/utils/format";
import type { InvoiceReminder, ReminderListResponse } from "@/types/api";

/**
 * Reiter «Erinnerungen» in /finances/invoices (F6, 1.18): Vorschläge des Jobs ``finance_reminders``
 * - die Kasse sendet ausgewählte oder alle gesammelt (mit der Gebühr der Stufe, 1.19 M2). Alle Abrufe im aktiven Buch (`bk`).
 */
export function RemindersPanel({ bk, money, canWrite }: {
  bk: (path: string) => string;
  money: (rp: number | null | undefined) => string;
  canWrite: boolean;
}) {
  const t = useTranslations("finances");
  const showToast = useToast();
  const [reminders, setReminders] = useState<InvoiceReminder[]>([]);
  const [pending, setPending] = useState(0);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  async function load() {
    setLoading(true);
    try {
      const data = await browserApiFetch<ReminderListResponse>(bk("/api/finance/invoices/reminders"));
      if (data) {
        setReminders(data.reminders.filter((r) => r.status === "proposed"));
        setPending(data.pending);
        setSelected(new Set());
      }
    } catch (error) {
      showToast(financeErrorMessage(error, t, "reminders.loadFailed"), "error");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function toggle(id: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function send(ids: string[]) {
    if (ids.length === 0) return;
    setBusy(true);
    try {
      const result = await browserApiFetch<{ sent: number; skipped: number }>(bk("/api/finance/invoices/reminders/send"), {
        method: "POST", body: JSON.stringify({ ids }),
      });
      showToast(t("reminders.sentResult", { sent: result?.sent ?? 0, skipped: result?.skipped ?? 0 }), "success");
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

  // Sammel-PDF für den Briefversand (1.19 M-b): ausgewählte Erinnerungen an Empfänger ohne E-Mail
  async function printForPost(ids: string[]) {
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

  return (
    <section className="panel">
      <DataToolbar
        title={t("reminders.title")}
        actions={canWrite ? (
          <>
            <button type="button" className="button-secondary button-ghost" disabled={busy || selected.size === 0} onClick={() => void printForPost([...selected])}>
              {t("reminders.printForPost", { count: selected.size })}
            </button>
            <button type="button" className="button-secondary button-ghost" disabled={busy || selected.size === 0} onClick={() => void send([...selected])}>
              {t("reminders.sendSelected", { count: selected.size })}
            </button>
            <button type="button" className="button-primary" disabled={busy || reminders.length === 0} onClick={() => void send(reminders.map((r) => r.id))} data-help-id="finances.reminders.send_all">
              {t("reminders.sendAll", { count: pending })}
            </button>
          </>
        ) : undefined}
      />
      <p className="muted">{t("reminders.lead")}</p>
      <DataTable
        columns={[
          "",
          t("reminders.colNumber"),
          t("reminders.colRecipient"),
          { key: "open", label: t("reminders.colOpen"), numeric: true },
          t("reminders.colDue"),
          t("reminders.colLevel"),
          t("reminders.colMode"),
          "",
        ]}
        emptyMessage={loading ? t("reminders.loading") : t("reminders.empty")}
      >
        {reminders.map((r) => (
          <tr key={r.id}>
            <td>
              {canWrite ? (
                <input type="checkbox" checked={selected.has(r.id)} onChange={() => toggle(r.id)} aria-label={t("reminders.selectAria", { number: r.invoice_number ?? "" })} />
              ) : null}
            </td>
            <td>{r.invoice_number ?? "–"}</td>
            <td>{r.recipient_name}</td>
            <td className="num num-end">{money(r.open_rappen)}</td>
            <td className="num">{r.due_date ? formatDate(r.due_date) : "–"}</td>
            <td>
              {r.kind ? t(`bank.stageKind.${r.kind}`) : t("reminders.levelLabel", { level: r.level })}
              {r.blocked ? <> <Badge variant="neutral">{t("reminders.blockedBadge")}</Badge></> : null}
              {r.fee_rappen ? <> <Badge variant="info">{t("reminders.feeBadge", { amount: money(r.fee_rappen) })}</Badge></> : null}
            </td>
            <td>{t(`reminders.mode.${r.mode}`)}</td>
            <td className="num-end">
              {canWrite ? (
                <>
                  <button type="button" className="button-secondary button-ghost" disabled={busy || r.blocked}
                    onClick={() => void getAndDownload(bk(`/api/finance/invoices/reminders/${r.id}/pdf`), "Mahnung.pdf").catch((error) => showToast(financeErrorMessage(error, t, "reminders.printFailed"), "error"))}>
                    {t("reminders.letter")}
                  </button>
                  <button type="button" className="button-secondary button-ghost" disabled={busy || r.blocked} onClick={() => void markSent(r.id)}>{t("reminders.markSent")}</button>
                  <button type="button" className="button-secondary button-ghost" disabled={busy} onClick={() => void cancel(r.id)}>{t("reminders.cancel")}</button>
                </>
              ) : null}
            </td>
          </tr>
        ))}
      </DataTable>
    </section>
  );
}
