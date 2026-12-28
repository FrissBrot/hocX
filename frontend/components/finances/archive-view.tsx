"use client";

import { useState } from "react";
import Link from "next/link";
import type { Route } from "next";
import { useLocale, useTranslations } from "next-intl";
import { useRouter, useSearchParams } from "next/navigation";

import { ArchiveImportDialog } from "@/components/finances/archive-import-dialog";
import { KasseHeader } from "@/components/finances/kasse-header";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { formatDate, formatMoney, formatTimestampDate } from "@/lib/utils/format";
import type { FinanceBook } from "@/types/api";
import type { ArchiveBatch } from "@/types/finance-archive";

type Props = { books: FinanceBook[]; initialBatches: ArchiveBatch[]; canManage: boolean; currency: string };

/** Kasse › Archiv (1.19 B0, Mockup Nr. 89): importierte alte Buchhaltungen je Geschäftsjahr. Nur Ablage für Statistik
 * und Kontrolle - nie Teil der Buchhaltung. Lesen mit finances.read (auch Revisor), Import/Löschen mit finances.manage. */
export function ArchiveView({ books, initialBatches, canManage, currency }: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const router = useRouter();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const [batches, setBatches] = useState<ArchiveBatch[]>(initialBatches);
  const [importing, setImporting] = useState(false);
  const money = (rappen: number, cur: string) => formatMoney(rappen / 100, cur || currency, locale, { currencyFirst: true });
  const detailHref = (id: string) => withBook(`/finances/archive/${id}`, bookQ) as Route;

  async function reload() {
    try {
      setBatches((await browserApiFetch<ArchiveBatch[]>(withBook("/api/finance/archive", bookQ))) ?? []);
    } catch {
      showToast(t("archive.loadFailed"), "error");
    }
  }

  async function remove(batch: ArchiveBatch) {
    const ok = await confirm({
      message: t("archive.deleteMessage", { year: batch.year_label, rows: batch.rows }),
      confirmLabel: t("archive.deleteConfirm"),
      tone: "danger",
    });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/finance/archive/${batch.id}`, { method: "DELETE" });
      showToast(t("archive.deleted", { year: batch.year_label }), "success");
      await reload();
    } catch {
      showToast(t("archive.deleteFailed"), "error");
    }
  }

  const importButton = canManage ? (
    <button type="button" className="button-primary" onClick={() => setImporting(true)} data-help-id="finances.archive.import">
      {t("archive.importButtonOpen")}
    </button>
  ) : null;

  return (
    <div className="finance-reports" data-help-id="finances.archive">
      <KasseHeader active="/finances/archive" showAccountsTab openCount={null} books={books} lead={t("archive.lead")} actions={importButton} />
      {!canManage ? <StatusBanner tone="info" message={t("archive.readOnly")} /> : null}
      {batches.length === 0 ? (
        <EmptyState title={t("archive.emptyTitle")} description={t("archive.emptyText")} actions={importButton} />
      ) : (
        <DataTable
          columns={[
            { key: "year", label: t("archive.colYear") },
            { key: "file", label: t("archive.colFile") },
            { key: "imported", label: t("archive.colImported") },
            { key: "rows", label: t("archive.colRows"), numeric: true },
            { key: "issues", label: t("archive.colIssuesCount"), numeric: true },
            { key: "income", label: t("archive.colIncome"), numeric: true },
            { key: "expense", label: t("archive.colExpense"), numeric: true },
            { key: "actions", label: t("archive.colActions") },
          ]}
        >
          {batches.map((batch) => (
            <tr key={batch.id}>
              <td>
                <Link className="finance-link-button" href={detailHref(batch.id)}>{batch.year_label}</Link>{" "}
                <Badge variant="warning">{t("archive.badge")}</Badge>
              </td>
              <td>{batch.source_filename}</td>
              <td className="num">
                {formatTimestampDate(batch.imported_at)}
                {batch.imported_by_name ? <span className="muted"> · {batch.imported_by_name}</span> : null}
              </td>
              <td className="num num-end">{batch.rows}</td>
              <td className="num num-end">{batch.warning_count > 0 ? <Badge variant="warning">{batch.warning_count}</Badge> : 0}</td>
              <td className="num num-end">{money(batch.income_rappen, batch.currency)}</td>
              <td className="num num-end">{money(batch.expense_rappen, batch.currency)}</td>
              <td>
                <ActionMenu
                  ariaLabel={t("archive.actionsFor", { year: batch.year_label })}
                  items={[
                    { label: t("archive.open"), onClick: () => router.push(detailHref(batch.id)) },
                    ...(canManage ? [
                      { label: t("archive.replace"), onClick: () => setImporting(true) },
                      { label: t("archive.delete"), onClick: () => void remove(batch), danger: true, separatorBefore: true },
                    ] : []),
                  ]}
                />
              </td>
            </tr>
          ))}
        </DataTable>
      )}
      <ArchiveImportDialog
        open={importing}
        bookId={bookQ}
        currency={currency}
        onClose={() => setImporting(false)}
        onImported={() => {
          setImporting(false);
          void reload();
        }}
      />
    </div>
  );
}
