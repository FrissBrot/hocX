"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ColumnMap, ColumnMappingModal, MappingTarget } from "@/components/import/column-mapping-modal";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { archiveAccountLabel, isFlagged, suggestArchiveAccount } from "@/lib/finances/archive";
import { withBook } from "@/lib/finances/book";
import { formatDate, formatMoney, formatTimestampDate } from "@/lib/utils/format";
import type { ArchiveImportResult, ArchivePreview, ArchiveRow, ArchiveYearPreview } from "@/types/finance-archive";

type Field = "date" | "text" | "amount" | "income" | "expense" | "category" | "balance" | "receipt";
const FIELDS: Field[] = ["date", "text", "amount", "income", "expense", "category", "balance", "receipt"];
const DATE_FORMATS = ["dd.mm.yyyy", "yyyy-mm-dd", "dd.mm.yy", "dd/mm/yyyy", "mm/dd/yyyy"] as const;
const DATE_FORMAT_KEYS: Record<string, string> = {
  "dd.mm.yyyy": "dd_mm_yyyy", "yyyy-mm-dd": "yyyy_mm_dd", "dd.mm.yy": "dd_mm_yy", "dd/mm/yyyy": "dd_mm_yyyy_slash", "mm/dd/yyyy": "mm_dd_yyyy",
};
const AUTO_YEAR = "auto";
const KNOWN_ERRORS = new Set([
  "options_invalid", "header_missing", "too_many_rows", "tabular_encoding", "tabular_too_large", "tabular_empty", "tabular_unreadable",
  "tabular_too_many_columns", "tabular_xls_unsupported", "tabular_unsupported_format", "tabular_busy", "date_required",
  "amount_required", "no_rows", "no_dates", "year_invalid", "account_invalid", "replace_required", "payload_invalid", "year_overlap",
]);

function amountMapped(preview: ArchivePreview): boolean {
  const map = preview.resolved_map;
  return Boolean(map.amount || map.income || map.expense);
}

/**
 * «Alte Buchhaltung importieren» (1.19 B0, Mockup Nr. 88): Excel/CSV als Archiv ablegen - nie als Buchungen. Gemeinsamer
 * Tabellen-Import (ColumnMappingModal): Datei, Zuordnung mit Beispielwert, erkannte Formate, Geschäftsjahr (aus dem
 * Datum oder fest), Kategorie → Konto (Vorschlag, bestätigen oder leer), Vorschau aller Zeilen mit Auffälligkeiten
 * (Filter «Nur Auffällige»), Rückfrage vor dem Ersetzen eines vorhandenen Jahres.
 */
export function ArchiveImportDialog({ open, bookId, currency, onClose, onImported }: {
  open: boolean; bookId: string | null; currency: string; onClose: () => void; onImported: (result: ArchiveImportResult) => void;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [dateFormat, setDateFormat] = useState<string | null>(null);
  const [decimal, setDecimal] = useState<string | null>(null);
  const [year, setYear] = useState<string>(AUTO_YEAR);
  const [knownYears, setKnownYears] = useState<ArchiveYearPreview[]>([]);
  const [onlyIssues, setOnlyIssues] = useState(false);
  const [preview, setPreview] = useState<ArchivePreview | null>(null);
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
    if (year !== AUTO_YEAR) data.append("year", year);
    return data;
  }

  async function loadPreview(file: File, map: ColumnMap<Field> | null): Promise<ArchivePreview> { // i18n-ok: Typ-Signatur, kein UI-Text
    const result = await browserApiFetch<ArchivePreview>(withBook("/api/finance/archive/preview", bookId), {
      method: "POST", body: form(file, map), timeoutMs: LONG_RUNNING_TIMEOUT_MS,
    });
    // Erkannte Formate nur anzeigen (dateFormat/decimal bleiben «automatisch», bis die Person wählt)
    if (year === AUTO_YEAR) setKnownYears(result.years);
    setPreview(result);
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
        })).join(" "),
        confirmLabel: t("archive.replaceConfirm"),
        tone: "danger",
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
    setYear(AUTO_YEAR);
    setKnownYears([]);
    setOnlyIssues(false);
    setPreview(null);
    setAccounts({});
    onClose();
  }

  const accountOptions = preview?.accounts ?? [];
  const yearOptions = knownYears.length ? knownYears : preview?.years ?? [];

  const dateCell = (row: ArchiveRow) =>
    row.entry_date ? formatDate(row.entry_date) : row.date_raw ? <em className="archive-raw">{row.date_raw}</em> : "";
  const amountCell = (row: ArchiveRow) =>
    row.amount_rappen != null ? money(row.amount_rappen) : row.amount_raw ? <em className="archive-raw">{row.amount_raw}</em> : "";

  return (
    <ColumnMappingModal<Field, ArchivePreview>
      open={open}
      onClose={close}
      title={t("archive.importTitle")}
      description={t("archive.importDescription")}
      targets={targets}
      loadPreview={loadPreview}
      onImport={runImport}
      errorMessage={errorMessage}
      refreshKey={`${dateFormat ?? ""}|${decimal ?? ""}|${year}`}
      help={<StatusBanner tone="info" message={t("archive.noEffect")} />}
      options={
        <div className="grid">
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
            <label className="field-stack">
              <span className="field-label">{t("archive.year")}</span>
              <Select value={year} onChange={(event) => setYear(event.target.value)}>
                <option value={AUTO_YEAR}>{t("archive.yearAuto")}</option>
                {yearOptions.map((item) => <option key={item.start} value={item.start}>{item.label}</option>)}
              </Select>
              <span className="field-help">{t("archive.yearHelp")}</span>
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
          <label className="checkbox-row">
            <input type="checkbox" checked={onlyIssues} onChange={(event) => setOnlyIssues(event.target.checked)} />
            <span>{t("archive.onlyIssues")}</span>
          </label>
        </div>
      }
      renderSummary={(result) => (
        <div className="grid">
          <span className="archive-summary">
            <Badge variant="warning">{t("archive.badge")}</Badge>{" "}
            {t("archive.summary", { rows: result.row_count, issues: result.warning_count })}
          </span>
          {result.years.map((item) => (
            <span key={item.start} className="muted">
              {t("archive.yearSummary", { year: item.label, rows: item.rows, income: money(item.income_rappen), expense: money(item.expense_rappen) })}
            </span>
          ))}
          {result.years.filter((item) => item.existing_imported_at).map((item) => (
            <StatusBanner key={`r-${item.start}`} tone="warning" message={t("archive.replaceMessage", {
              year: item.label, date: formatTimestampDate(item.existing_imported_at), rows: item.existing_rows ?? 0,
            })} />
          ))}
          {result.years.some((item) => item.has_live_bookings) ? <StatusBanner tone="info" message={t("archive.liveYears")} /> : null}
          {!amountMapped(result) ? <StatusBanner tone="warning" message={t("archive.errors.amount_required")} /> : null}
        </div>
      )}
      previewColumns={[t("archive.colRow"), t("archive.colDate"), t("archive.colText"), t("archive.colCategory"), t("archive.colAmount"),
        t("archive.colYear"), t("archive.colIssues")]}
      renderRows={(result) => result.rows
        .filter((row) => !onlyIssues || isFlagged(row.warnings))
        .map((row) => (
          <tr key={row.row_number}>
            <td className="num">{row.row_number}</td>
            <td className="num">{dateCell(row)}</td>
            <td>{row.text}</td>
            <td>{row.category}</td>
            <td className="num num-end">{amountCell(row)}</td>
            <td>{result.years.find((item) => item.start === row.year_start)?.label ?? ""}</td>
            <td>
              {row.warnings.map((code) => (
                <Badge key={code} variant={code === "sum_row" || code === "carry_forward" ? "neutral" : "warning"}>{t(`archive.warnings.${code}`)}</Badge>
              ))}
            </td>
          </tr>
        ))}
      canImport={(result) => result.years.length > 0 && Boolean(result.resolved_map.date) && amountMapped(result)}
      importLabel={() => t("archive.importButton")}
      footerNote={(result) => t("archive.footer", { rows: result.row_count })}
    />
  );
}
