"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import type { Route } from "next";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { KasseHeader } from "@/components/finances/kasse-header";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { SearchInput } from "@/components/ui/search-input";
import { archiveRefLabel, foldText, isFlagged } from "@/lib/finances/archive";
import { withBook } from "@/lib/finances/book";
import { formatDate, formatMoney, formatTimestampDate } from "@/lib/utils/format";
import type { FinanceBook } from "@/types/api";
import type { ArchiveBatchDetail, ArchiveEntry } from "@/types/finance-archive";

/** Ein Archivjahr (1.19 B0, Mockup Nr. 89): Kopf mit Kennzeichnung «Import/Archiv (ungeprüft)», alle Zeilen mit
 * Auffälligkeiten (Filter «Nur Auffällige», Suche), Summen je Kategorie mit Zusatz «ungeprüft». Nur lesen. */
export function ArchiveYearView({ books, detail }: { books: FinanceBook[]; detail: ArchiveBatchDetail }) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const [onlyIssues, setOnlyIssues] = useState(false);
  const [query, setQuery] = useState("");
  const { batch } = detail;
  const money = (rappen: number | null) => (rappen == null ? "" : formatMoney(rappen / 100, batch.currency, locale, { currencyFirst: true }));

  const visible = useMemo(() => {
    const needle = foldText(query);
    return detail.entries.filter((row) => (!onlyIssues || isFlagged(row.warnings))
      && (!needle || foldText(`${row.text} ${row.category} ${row.receipt}`).includes(needle)));
  }, [detail.entries, onlyIssues, query]);

  const amountCell = (row: ArchiveEntry, side: "income" | "expense") => {
    if (row.amount_rappen == null) return side === "income" && row.amount_raw ? <em className="archive-raw">{row.amount_raw}</em> : "";
    if (side === "income") return row.amount_rappen > 0 ? money(row.amount_rappen) : "";
    return row.amount_rappen < 0 ? money(-row.amount_rappen) : "";
  };
  const counted = (row: ArchiveEntry) => row.kind === "entry";

  return (
    <div className="finance-reports archive-year">
      <KasseHeader active="/finances/archive" showAccountsTab openCount={null} books={books} lead={t("archive.lead")} />
      <section className="card archive-year-head">
        <div className="archive-year-title">
          <h2>{t("archive.yearTitle", { year: batch.year_label })}</h2>
          <Badge variant="warning">{t("archive.badge")}</Badge>
        </div>
        <p className="muted">
          {t("archive.yearSource", { file: batch.source_filename, date: formatTimestampDate(batch.imported_at) })} {t("archive.notLedger")}
        </p>
        <Link className="finance-link-button" href={withBook("/finances/archive", bookQ) as Route}>{t("archive.back")}</Link>
      </section>

      <section className="grid">
        <h3>{t("archive.categoryTotals")}</h3>
        <DataTable
          columns={[
            { key: "category", label: t("archive.colCategory") },
            { key: "account", label: t("archive.colAccount") },
            { key: "rows", label: t("archive.colRows"), numeric: true },
            { key: "income", label: t("archive.colIncome"), numeric: true },
            { key: "expense", label: t("archive.colExpense"), numeric: true },
          ]}
        >
          {detail.categories.map((category) => (
            <tr key={category.category || "-"}>
              <td>{category.category || <span className="muted">{t("archive.noCategory")}</span>}</td>
              <td>{archiveRefLabel(category, t)}</td>
              <td className="num num-end">{category.rows}</td>
              <td className="num num-end">{money(category.income_rappen)}</td>
              <td className="num num-end">{money(category.expense_rappen)}</td>
            </tr>
          ))}
          <tr className="archive-total-row">
            <th scope="row" colSpan={3}>{t("archive.totalUnverified")}</th>
            <td className="num num-end">{money(batch.income_rappen)}</td>
            <td className="num num-end">{money(batch.expense_rappen)}</td>
          </tr>
        </DataTable>
      </section>

      <section className="grid">
        <div className="list-filter-row">
          <SearchInput value={query} onChange={setQuery} placeholder={t("archive.search")} />
          <label className="checkbox-row">
            <input type="checkbox" checked={onlyIssues} onChange={(event) => setOnlyIssues(event.target.checked)} />
            <span>{t("archive.onlyIssues")}</span>
          </label>
        </div>
        <DataTable
          columns={[
            { key: "row", label: t("archive.colRow"), numeric: true },
            { key: "date", label: t("archive.colDate") },
            { key: "text", label: t("archive.colText") },
            { key: "category", label: t("archive.colCategory") },
            { key: "income", label: t("archive.colIncome"), numeric: true },
            { key: "expense", label: t("archive.colExpense"), numeric: true },
            { key: "issues", label: t("archive.colIssues") },
          ]}
          emptyMessage={t("archive.noRows")}
        >
          {visible.map((row) => (
            <tr key={row.row_number} className={counted(row) ? undefined : "archive-row-muted"}>
              <td className="num num-end">{row.row_number}</td>
              <td className="num">{row.entry_date ? formatDate(row.entry_date) : row.date_raw ? <em className="archive-raw">{row.date_raw}</em> : ""}</td>
              <td>{row.text}</td>
              <td>{row.category}</td>
              <td className="num num-end">{amountCell(row, "income")}</td>
              <td className="num num-end">{amountCell(row, "expense")}</td>
              <td>
                {row.warnings.map((code) => (
                  <Badge key={code} variant={code === "sum_row" || code === "carry_forward" ? "neutral" : "warning"}>{t(`archive.warnings.${code}`)}</Badge>
                ))}
              </td>
            </tr>
          ))}
        </DataTable>
      </section>
    </div>
  );
}
