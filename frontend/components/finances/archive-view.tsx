"use client";

import { useState } from "react";
import Link from "next/link";
import type { Route } from "next";
import { useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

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
import { formatTimestampDate } from "@/lib/utils/format";
import type { FinanceBook } from "@/types/api";
import type { ArchiveBatch } from "@/types/finance-archive";

type Props = { books: FinanceBook[]; initialBatches: ArchiveBatch[]; canManage: boolean; currency: string };

/** Kasse › Archiv (1.19 B0, Mockup Nr. 89): importierte alte Buchhaltungen je Geschäftsjahr. Nur Ablage für Statistik
 * und Kontrolle - nie Teil der Buchhaltung. Lesen mit finances.read (auch Revisor), Import/Löschen mit finances.manage. */
export function ArchiveView({ books, initialBatches, canManage, currency }: Props) {
  const t = useTranslations("finances");
  const showToast = useToast();
  const confirm = useConfirm();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const [batches, setBatches] = useState<ArchiveBatch[]>(initialBatches);
  const [importing, setImporting] = useState(false);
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
      title: t("archive.deleteTitle", { year: batch.year_label }),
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
            { key: "book", label: t("archive.book") },
            { key: "file", label: t("archive.colFile") },
            { key: "imported", label: t("archive.colImported") },
            { key: "rows", label: t("archive.colRows"), numeric: true },
            { key: "issues", label: t("archive.colIssuesCount") },
            { key: "actions", label: t("archive.colActions") },
          ]}
        >
          {batches.map((batch) => (
            <tr key={batch.id}>
              <td>
                <Link className="finance-link-button" href={detailHref(batch.id)}>{batch.year_label}</Link>
              </td>
              <td>{batch.book_name}</td>
              <td>{batch.source_filename}</td>
              <td className="num">
                {batch.imported_by_name
                  ? t("archive.importedBy", { date: formatTimestampDate(batch.imported_at), name: batch.imported_by_name })
                  : formatTimestampDate(batch.imported_at)}
              </td>
              <td className="num num-end">{batch.rows}</td>
              <td>
                {batch.warning_count > 0
                  ? <Badge variant="warning">{t("archive.issuesCount", { count: batch.warning_count })}</Badge>
                  : <span className="muted">–</span>}
              </td>
              <td className="archive-row-actions">
                <Link className="button-secondary" href={detailHref(batch.id)}>{t("archive.open")}</Link>
                {canManage ? (
                <ActionMenu
                  ariaLabel={t("archive.actionsFor", { year: batch.year_label })}
                  items={[
                      { label: t("archive.replace"), onClick: () => setImporting(true) },
                      { label: t("archive.delete"), onClick: () => void remove(batch), danger: true, separatorBefore: true },
                  ]}
                />
                ) : null}
              </td>
            </tr>
          ))}
        </DataTable>
      )}
      <ArchiveImportDialog
        open={importing}
        bookId={bookQ}
        bookName={(books.find((book) => book.id === bookQ) ?? books.find((book) => book.is_default))?.name ?? null}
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
