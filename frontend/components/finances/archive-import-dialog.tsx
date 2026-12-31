"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ColumnMap, ColumnMappingModal, MappingTarget } from "@/components/import/column-mapping-modal";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { ARCHIVE_INFO_WARNINGS, archiveAccountLabel, isFlagged, suggestArchiveAccount } from "@/lib/finances/archive";
import { withBook } from "@/lib/finances/book";
import { formatDate, formatMoney, formatTimestampDate } from "@/lib/utils/format";
import type { ArchiveImportResult, ArchivePreview, ArchiveRow, ArchiveYearPreview } from "@/types/finance-archive";

type Field = "date" | "text" | "amount" | "income" | "expense" | "category" | "balance" | "receipt";
const FIELDS: Field[] = ["date", "text", "amount", "income", "expense", "category", "balance", "receipt"];
const DATE_FORMATS = ["dd.mm.yyyy", "yyyy-mm-dd", "dd.mm.yy", "dd/mm/yyyy", "mm/dd/yyyy"] as const;
const DATE_FORMAT_KEYS: Record<string, string> = {
  "dd.mm.yyyy": "dd_mm_yyyy", "yyyy-mm-dd": "yyyy_mm_dd", "dd.mm.yy": "dd_mm_yy", "dd/mm/yyyy": "dd_mm_yyyy_slash", "mm/dd/yyyy": "mm_dd_yyyy",
};
const KNOWN_ERRORS = new Set([
  "options_invalid", "header_missing", "too_many_rows", "tabular_encoding", "tabular_too_large", "tabular_empty", "tabular_unreadable",
  "tabular_too_many_columns", "tabular_xls_unsupported", "tabular_unsupported_format", "tabular_busy", "date_required",
  "amount_required", "no_rows", "no_dates", "year_invalid", "year_required", "account_invalid", "replace_required", "payload_invalid", "year_overlap",
]);

function amountMapped(preview: ArchivePreview): boolean {
  const map = preview.resolved_map;
  return Boolean(map.amount || map.income || map.expense);
}

/**
 * «Alte Buchhaltung importieren» (1.19 B0, Mockup «Finanz-Archiv Import»): Excel/CSV als Archiv ablegen - nie als
 * Buchungen. Gemeinsamer Tabellen-Import (ColumnMappingModal) im geführten Ablauf Datei → Zuordnung (je Spalte mit
 * Beispiel, erkannte Formate, Kategorie → Konto) → Prüfen (Kennzahlen, Aufteilung je Geschäftsjahr, alle Zeilen mit
 * Auffälligkeiten, «Nur Auffällige») → Importieren (Zusammenfassung, Rückfrage vor dem Ersetzen).
 *
 * Entscheide 30.12.2026: jede Zeile kommt ins Geschäftsjahr ihres Datums (eine Datei kann mehrere Jahre füllen, kein
 * festes Jahr mehr); ein Datum ohne Jahr, das der Wochentag nicht eindeutig zuordnet, braucht die Wahl eines
 * Geschäftsjahrs in «Prüfen» - nie still ins Vorjahr.
 */
export function ArchiveImportDialog({ open, bookId, bookName, currency, onClose, onImported }: {
  open: boolean; bookId: string | null; bookName?: string | null; currency: string; onClose: () => void;
  onImported: (result: ArchiveImportResult) => void;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [dateFormat, setDateFormat] = useState<string | null>(null);
  const [decimal, setDecimal] = useState<string | null>(null);
  const [undatedYear, setUndatedYear] = useState<string | null>(null);
  const [onlyIssues, setOnlyIssues] = useState(false);
  const [preview, setPreview] = useState<ArchivePreview | null>(null);
  const [fileName, setFileName] = useState("");
  const [accounts, setAccounts] = useState<Record<string, string | null>>({});
  const money = (rappen: number | null) => (rappen == null ? "" : formatMoney(rappen / 100, currency, locale, { currencyFirst: true }));

  const targets: MappingTarget<Field>[] = FIELDS.map((field) => ({ field, label: t(`archive.fields.${field}`), required: field === "date" }));

  function errorMessage(error: unknown): string {
    const code = error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail
      ? String((error.detail as { code: unknown }).code) : "";
    return KNOWN_ERRORS.has(code) ? t(`archive.errors.${code}`) : t("archive.errors.generic");
  }

  function form(file: File, map: ColumnMap<Field> | null): FormData {
    const data = new FormData();
    data.append("file", file);
    if (map) data.append("column_map", JSON.stringify(map));
    if (dateFormat) data.append("date_format", dateFormat);
    if (decimal) data.append("decimal", decimal);
    if (undatedYear) data.append("undated_year", undatedYear);
    return data;
  }

  async function loadPreview(file: File, map: ColumnMap<Field> | null): Promise<ArchivePreview> { // i18n-ok: Typ-Signatur, kein UI-Text
    const result = await browserApiFetch<ArchivePreview>(withBook("/api/finance/archive/preview", bookId), {
      method: "POST", body: form(file, map), timeoutMs: LONG_RUNNING_TIMEOUT_MS,
    });
    // Erkannte Formate nur anzeigen (dateFormat/decimal bleiben «automatisch», bis die Person wählt)
    setPreview(result);
    setFileName(file.name);
    // Vorschlag je Kategorie nur für neue Kategorien; eine bestätigte oder geleerte Auswahl bleibt
    setAccounts((current) => {
      const next: Record<string, string | null> = {};
      for (const category of result.categories) {
        next[category.category] = category.category in current
          ? current[category.category] : suggestArchiveAccount(category, result.accounts, t);
      }
      return next;
    });
    return result;
  }

  async function runImport(file: File, map: ColumnMap<Field>) {
    const replacing = (preview?.years ?? []).filter((item) => item.existing_imported_at);
    if (replacing.length) {
      const ok = await confirm({
        title: t("archive.replaceTitle"),
        message: replacing.map((item) => t("archive.replaceMessage", {
          year: item.label, date: formatTimestampDate(item.existing_imported_at), rows: item.existing_rows ?? 0,
        })).join(" ") + " " + t("archive.replaceUnaffected"),
        confirmLabel: t("archive.replaceConfirm"),
      });
      if (!ok) throw new Error("cancelled"); // i18n-ok: interner Abbruch, kein UI-Text (Dialog bleibt offen)
    }
    const data = form(file, map);
    data.append("payload", JSON.stringify({ category_accounts: accounts, replace: replacing.length > 0 }));
    try {
      const result = await browserApiFetch<ArchiveImportResult>(withBook("/api/finance/archive/imports", bookId), {
        method: "POST", body: data, timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      const rows = result.batches.reduce((sum, item) => sum + item.rows, 0);
      showToast(t("archive.imported", { years: result.batches.length, rows }), "success");
      onImported(result);
    } catch (error) {
      showToast(errorMessage(error), "error");
      throw error;
    }
  }

  function close() {
    setDateFormat(null);
    setDecimal(null);
    setUndatedYear(null);
    setOnlyIssues(false);
    setPreview(null);
    setFileName("");
    setAccounts({});
    onClose();
  }

  const accountOptions = preview?.accounts ?? [];
  const yearMissing = (result: ArchivePreview) => result.rows.some((row) => row.warnings.includes("year_missing"));

  const dateCell = (row: ArchiveRow) =>
    row.entry_date ? formatDate(row.entry_date) : row.date_raw ? <em className="archive-raw">{row.date_raw}</em> : "";
  const amountCell = (row: ArchiveRow, side: "income" | "expense") => {
    if (row.amount_rappen == null) return side === "income" && row.amount_raw ? <em className="archive-raw">{row.amount_raw}</em> : "";
    if (side === "income") return row.amount_rappen > 0 ? money(row.amount_rappen) : "";
    return row.amount_rappen < 0 ? money(-row.amount_rappen) : "";
  };
  const balanceCell = (row: ArchiveRow) =>
    row.balance_rappen != null ? money(row.balance_rappen) : row.balance_raw ? <em className="archive-raw">{row.balance_raw}</em> : "";
  const formatLabel = (result: ArchivePreview) => t("archive.detected", {
    date: t(`bank.csv.dateFormats.${DATE_FORMAT_KEYS[dateFormat ?? result.date_format] ?? "dd_mm_yyyy"}`),
    number: (decimal ?? result.decimal) === "," ? "1.234,50" : "1’234.50",
  });

  return (
    <ColumnMappingModal<Field, ArchivePreview>
      open={open}
      onClose={close}
      title={t("archive.importTitle")}
      description={fileName || t("archive.importDescription")}
      targets={targets}
      loadPreview={loadPreview}
      onImport={runImport}
      errorMessage={errorMessage}
      refreshKey={`${dateFormat ?? ""}|${decimal ?? ""}|${undatedYear ?? ""}`}
      mappingLayout="columns"
      mappingNote={formatLabel}
      help={<StatusBanner tone="info" message={t("archive.noEffect")} />}
      stepped={{
        fileOptions: (
          <dl className="archive-import-facts">
            <dt>{t("archive.book")}</dt>
            <dd>{bookName ?? t("archive.defaultBook")}</dd>
            <dt>{t("archive.year")}</dt>
            <dd>{t("archive.yearByDate")}</dd>
          </dl>
        ),
        canReview: (result) => !yearMissing(result),
        reviewOptions: (result) => (
          <div className="grid">
            <section className="archive-import-kpis" aria-label={t("archive.kpiLabel")}>
              <StatTile label={t("archive.kpiRows")} value={<span className="num">{result.row_count}</span>} hint={t("archive.kpiRowsHint")} />
              <StatTile label={t("archive.kpiIssues")} value={<span className="num">{result.warning_count}</span>} hint={t("archive.kpiIssuesHint")} />
              <StatTile label={t("archive.kpiClean")} value={<span className="num">{result.row_count - result.warning_count}</span>} />
            </section>
            {result.undated_rows > 0 ? (
              <div className="grid">
                <StatusBanner
                  tone={yearMissing(result) ? "warning" : "info"}
                  message={t("archive.undatedMessage", { count: result.undated_rows })}
                />
                <label className="field-stack archive-undated-year">
                  <span className="field-label">{t("archive.undatedYear")}</span>
                  <SearchableSelect
                    options={result.undated_options}
                    getId={(item) => item.start}
                    getLabel={(item) => item.label}
                    value={undatedYear}
                    onChange={(item) => setUndatedYear(item?.start ?? null)}
                    placeholder={t("archive.undatedChoose")}
                    triggerProps={{ "aria-label": t("archive.undatedYear") }}
                  />
                  <span className="field-help">{t("archive.undatedHelp")}</span>
                </label>
              </div>
            ) : null}
            {result.years.length > 0 ? (
              <DataTable
                density="compact"
                columns={[
                  { key: "year", label: t("archive.colYear") },
                  { key: "rows", label: t("archive.colRows"), numeric: true },
                  { key: "issues", label: t("archive.colIssuesCount"), numeric: true },
                  { key: "income", label: t("archive.colIncome"), numeric: true },
                  { key: "expense", label: t("archive.colExpense"), numeric: true },
                ]}
              >
                {result.years.map((item) => (
                  <tr key={item.start}>
                    <td>
                      {item.label}
                      {item.existing_imported_at ? <> <Badge variant="warning">{t("archive.replacesBadge")}</Badge></> : null}
                    </td>
                    <td className="num num-end">{item.rows}</td>
                    <td className="num num-end">{item.warning_count}</td>
                    <td className="num num-end">{money(item.income_rappen)}</td>
                    <td className="num num-end">{money(item.expense_rappen)}</td>
                  </tr>
                ))}
              </DataTable>
            ) : null}
            {result.years.some((item) => item.has_live_bookings) ? <StatusBanner tone="info" message={t("archive.liveYears")} /> : null}
            <Switch checked={onlyIssues} onChange={setOnlyIssues} label={t("archive.onlyIssues")} />
          </div>
        ),
        renderConfirm: (result) => (
          <div className="grid">
            <dl className="archive-import-facts">
              <dt>{t("archive.yearsLabel", { count: result.years.length })}</dt>
              <dd>
                {result.years.map((item) => (
                  <span key={item.start} className="archive-import-fact-line">
                    {t("archive.confirmYear", { year: item.label, book: bookName ?? t("archive.defaultBook"), rows: item.rows })}
                  </span>
                ))}
              </dd>
              <dt>{t("archive.colFile")}</dt>
              <dd>{fileName}</dd>
              <dt>{t("archive.colRows")}</dt>
              <dd className="num">{t("archive.confirmRows", { rows: result.row_count, issues: result.warning_count })}</dd>
              <dt>{t("archive.marking")}</dt>
              <dd><Badge variant="warning">{t("archive.badge")}</Badge></dd>
            </dl>
            {result.years.filter((item) => item.existing_imported_at).map((item) => (
              <StatusBanner key={`r-${item.start}`} tone="warning" message={t("archive.replaceMessage", {
                year: item.label, date: formatTimestampDate(item.existing_imported_at), rows: item.existing_rows ?? 0,
              })} />
            ))}
          </div>
        ),
      }}
      options={
        <div className="grid">
          {!amountMapped(preview ?? ({ resolved_map: {} } as ArchivePreview)) && preview ? (
            <StatusBanner tone="error" message={`${t("archive.amountMissingTitle")} ${t("archive.amountMissingText")}`} />
          ) : null}
          <div className="csv-import-mapping-grid">
            <label className="field-stack">
              <span className="field-label">{t("archive.dateFormat")}</span>
              <SearchableSelect
                options={[...DATE_FORMATS]}
                getId={(item) => item}
                getLabel={(item) => t(`bank.csv.dateFormats.${DATE_FORMAT_KEYS[item]}`)}
                value={dateFormat ?? preview?.date_format ?? null}
                onChange={(item) => item && setDateFormat(item)}
              />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("archive.decimal")}</span>
              <Select value={decimal ?? preview?.decimal ?? "."} onChange={(event) => setDecimal(event.target.value)}>
                <option value=".">{t("bank.csv.decimalPoint")}</option>
                <option value=",">{t("bank.csv.decimalComma")}</option>
              </Select>
            </label>
          </div>
          {preview && preview.categories.length > 0 ? (
            <fieldset className="archive-category-map">
              <legend className="field-label">{t("archive.categoryTitle")}</legend>
              <p className="field-help">{t("archive.categoryHelp")}</p>
              <DataTable
                density="compact"
                columns={[
                  { key: "category", label: t("archive.colCategory") },
                  { key: "rows", label: t("archive.colRows"), numeric: true },
                  { key: "account", label: t("archive.colAccount") },
                ]}
              >
                {preview.categories.map((category) => (
                  <tr key={category.category}>
                    <td>{category.category}</td>
                    <td className="num num-end">{category.rows}</td>
                    <td>
                      <SearchableSelect
                        options={accountOptions}
                        getId={(account) => account.id}
                        getLabel={(account) => archiveAccountLabel(account, t)}
                        value={accounts[category.category] ?? null}
                        onChange={(account) => setAccounts((current) => ({ ...current, [category.category]: account?.id ?? null }))}
                        nullLabel={t("archive.noAccount")}
                        triggerProps={{ "aria-label": t("archive.accountFor", { category: category.category }) }}
                      />
                    </td>
                  </tr>
                ))}
              </DataTable>
            </fieldset>
          ) : null}
        </div>
      }
      renderSummary={() => null}
      previewColumns={[t("archive.colRow"), t("archive.colDate"), t("archive.colText"), t("archive.colCategory"),
        t("archive.colIncome"), t("archive.colExpense"), t("archive.colBalance"), t("archive.colIssues")]}
      renderRows={(result) => result.rows
        .filter((row) => !onlyIssues || isFlagged(row.warnings))
        .map((row) => (
          <tr key={row.row_number}>
            <td className="num">{row.row_number}</td>
            <td className="num">{dateCell(row)}</td>
            <td>{row.text}</td>
            <td>{row.category}</td>
            <td className="num num-end">{amountCell(row, "income")}</td>
            <td className="num num-end">{amountCell(row, "expense")}</td>
            <td className="num num-end">{balanceCell(row)}</td>
            <td>
              {row.warnings.length === 0 ? <span className="muted">–</span> : row.warnings.map((code) => (
                <Badge key={code} variant={ARCHIVE_INFO_WARNINGS.has(code) ? "neutral" : "warning"}>{t(`archive.warnings.${code}`)}</Badge>
              ))}
            </td>
          </tr>
        ))}
      canImport={(result) => result.years.length > 0 && Boolean(result.resolved_map.date) && amountMapped(result) && !yearMissing(result)}
      importLabel={() => t("archive.importButton")}
      footerNote={() => t("archive.footerTolerant")}
    />
  );
}
