"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ColumnMap, ColumnMappingModal, MappingTarget } from "@/components/import/column-mapping-modal";
import { Badge } from "@/components/ui/badge";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { BankCsvPreview, BankImportDetail } from "@/types/api";

type Field = "booking_date" | "value_date" | "text" | "amount" | "credit" | "debit" | "balance" | "reference" | "counterparty" | "counterparty_iban";
const FIELDS: Field[] = ["booking_date", "value_date", "text", "amount", "credit", "debit", "balance", "reference", "counterparty", "counterparty_iban"];
const DATE_FORMATS = ["dd.mm.yyyy", "yyyy-mm-dd", "dd.mm.yy", "dd/mm/yyyy", "mm/dd/yyyy"] as const;
const DECIMALS = [".", ","] as const;
const DATE_FORMAT_KEYS: Record<string, string> = {
  "dd.mm.yyyy": "dd_mm_yyyy", "yyyy-mm-dd": "yyyy_mm_dd", "dd.mm.yy": "dd_mm_yy", "dd/mm/yyyy": "dd_mm_yyyy_slash", "mm/dd/yyyy": "mm_dd_yyyy",
};
const KNOWN_ERRORS = new Set([
  "booking_date_required", "amount_required", "no_valid_rows", "options_invalid", "header_missing", "too_many_rows",
  "tabular_encoding", "tabular_too_large", "tabular_empty", "tabular_unreadable", "tabular_too_many_columns",
  "tabular_xls_unsupported", "tabular_unsupported_format", "tabular_busy", "duplicate_import", "issues_unconfirmed", "year_required",
]);

function issuesOf(preview: BankCsvPreview): boolean {
  return preview.error_count > 0 || preview.similar_count > 0 || preview.balance_check === "mismatch" || preview.balance_check === "incomplete";
}

/**
 * Kontoauszug als CSV oder Excel (1.19 C4, Mockup Nr. 92): Spalten zuordnen (gemerkt je Geldkonto), Datumsformat und
 * Dezimalzeichen, Vorschau der ersten Zeilen wie hocX sie liest, Saldo-Kontrolle und schon vorhandene Zeilen. Danach
 * derselbe Abgleich wie bei camt. Gemeinsamer Dialog des Tabellen-Imports (ColumnMappingModal).
 */
export function BankCsvImport({ open, accountId, currency, onClose, onImported }: {
  open: boolean; accountId: string | null; currency: string; onClose: () => void; onImported: (detail: BankImportDetail) => void;
}) {
  const t = useTranslations("finances.bank.csv");
  const locale = useLocale();
  const showToast = useToast();
  const [dateFormat, setDateFormat] = useState<string | null>(null);
  const [decimal, setDecimal] = useState<string | null>(null);
  const [remember, setRemember] = useState(true);
  // Hinweise (fehlerhafte Zeilen, Saldo geht nicht auf, mögliche Doppelte) müssen bewusst bestätigt werden
  const [acceptIssues, setAcceptIssues] = useState(false);
  const [hasIssues, setHasIssues] = useState(false);
  // Datum ohne Jahr ohne eindeutigen Wochentag: Jahr wählt die Person (Entscheid 30.12.2026, nie still raten)
  const [undatedYear, setUndatedYear] = useState<number | null>(null);
  const money = (rappen: number | null) => (rappen == null ? "" : formatMoney(rappen / 100, currency, locale, { currencyFirst: true }));

  const targets: MappingTarget<Field>[] = FIELDS.map((field) => ({ field, label: t(`fields.${field}`), required: field === "booking_date" }));

  function errorMessage(error: unknown): string {
    const code = error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail
      ? String((error.detail as { code: unknown }).code) : "";
    return KNOWN_ERRORS.has(code) ? t(`errors.${code}`) : t("errors.generic");
  }

  function form(file: File, map: ColumnMap<Field> | null): FormData {
    const data = new FormData();
    data.append("file", file);
    data.append("account_id", accountId ?? "");
    if (map) data.append("column_map", JSON.stringify(map));
    if (dateFormat) data.append("date_format", dateFormat);
    if (decimal) data.append("decimal", decimal);
    if (undatedYear) data.append("undated_year", String(undatedYear));
    return data;
  }

  async function loadPreview(file: File, map: ColumnMap<Field> | null): Promise<BankCsvPreview> { // i18n-ok: Typ-Signatur, kein UI-Text
    const preview = await browserApiFetch<BankCsvPreview>("/api/finance/bank/csv-preview", {
      method: "POST", body: form(file, map), timeoutMs: LONG_RUNNING_TIMEOUT_MS,
    });
    setDateFormat(preview.date_format);
    setDecimal(preview.decimal);
    setHasIssues(issuesOf(preview));
    setAcceptIssues(false);
    return preview;
  }

  async function runImport(file: File, map: ColumnMap<Field>) {
    const data = form(file, map);
    data.append("remember", remember ? "true" : "false");
    data.append("accept_issues", acceptIssues ? "true" : "false");
    try {
      const detail = await browserApiFetch<BankImportDetail>("/api/finance/bank/csv-imports", {
        method: "POST", body: data, timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      showToast(t("imported", { lines: detail.import.line_count }), "success");
      onImported(detail);
    } catch (error) {
      showToast(errorMessage(error), "error");
      throw error;
    }
  }

  function close() {
    setDateFormat(null);
    setDecimal(null);
    setRemember(true);
    setAcceptIssues(false);
    setHasIssues(false);
    setUndatedYear(null);
    onClose();
  }

  return (
    <ColumnMappingModal<Field, BankCsvPreview>
      open={open}
      onClose={close}
      title={t("title")}
      description={t("description")}
      targets={targets}
      loadPreview={loadPreview}
      onImport={runImport}
      errorMessage={errorMessage}
      refreshKey={`${dateFormat ?? ""}|${decimal ?? ""}|${undatedYear ?? ""}`}
      mappingLayout="columns"
      help={<p className="field-help">{t("helpCamt")}</p>}
      options={
        <div className="grid">
          <fieldset className="tabular-import-mapping">
          <legend className="field-label">{t("detected")}</legend>
          <div className="csv-import-mapping-grid">
            <label className="field-stack">
              <span className="field-label">{t("dateFormat")}</span>
              <SearchableSelect
                options={[...DATE_FORMATS]}
                getId={(item) => item}
                getLabel={(item) => t(`dateFormats.${DATE_FORMAT_KEYS[item]}`)}
                value={dateFormat}
                onChange={(item) => item && setDateFormat(item)}
              />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("decimal")}</span>
              <SearchableSelect
                options={[...DECIMALS]}
                getId={(item) => item}
                getLabel={(item) => t(item === "." ? "decimalPoint" : "decimalComma")}
                value={decimal}
                onChange={(item) => item && setDecimal(item)}
              />
            </label>
          </div>
          </fieldset>
          <label className="checkbox-row">
            <input type="checkbox" checked={remember} onChange={(event) => setRemember(event.target.checked)} />
            <span>{t("remember")}</span>
          </label>
          {hasIssues ? (
            <label className="checkbox-row">
              <input type="checkbox" checked={acceptIssues} onChange={(event) => setAcceptIssues(event.target.checked)} />
              <span>{t("acceptIssues")}</span>
            </label>
          ) : null}
        </div>
      }
      renderSummary={(preview) => (
        <div className="grid">
          {preview.remembered ? <StatusBanner tone="info" message={t("rememberedUsed")} /> : null}
          {preview.undated_rows > 0 ? (
            <>
              <StatusBanner
                tone={preview.rows.some((row) => row.errors.includes("year_missing")) ? "warning" : "info"}
                message={t("undatedMessage", { count: preview.undated_rows })}
              />
              <label className="field-stack">
                <span className="field-label">{t("undatedYear")}</span>
                <Select value={undatedYear ? String(undatedYear) : ""} onChange={(event) => setUndatedYear(event.target.value ? Number(event.target.value) : null)}>
                  <option value="">{t("undatedChoose")}</option>
                  {preview.undated_options.map((year) => <option key={year} value={year}>{year}</option>)}
                </Select>
              </label>
            </>
          ) : null}
          <span>{t("summary", { valid: preview.valid_count, errors: preview.error_count, credits: money(preview.credits_rappen), debits: money(preview.debits_rappen) })}</span>
          {preview.balance_check === "ok" ? (
            <StatusBanner tone="success" message={t("balanceOk", { opening: money(preview.opening_rappen), closing: money(preview.closing_rappen) })} />
          ) : preview.balance_check === "mismatch" ? (
            <StatusBanner tone="warning" message={t("balanceMismatch")} />
          ) : preview.balance_check === "incomplete" ? (
            <StatusBanner tone="warning" message={t("balanceIncomplete")} />
          ) : null}
          {preview.error_count > 0 ? <StatusBanner tone="warning" message={t("errorRows", { count: preview.error_count })} /> : null}
          {preview.known_count > 0 ? <StatusBanner tone="info" message={t("known", { count: preview.known_count })} /> : null}
          {preview.similar_count > 0 ? <StatusBanner tone="warning" message={t("similar", { count: preview.similar_count })} /> : null}
        </div>
      )}
      previewColumns={[t("colRow"), t("colDate"), t("colText"), t("colAmount"), t("colBalance"), t("colStatus")]}
      renderRows={(preview) => preview.rows.map((row) => (
        <tr key={row.row_number}>
          <td>{row.row_number}</td>
          <td>{row.booking_date ? formatDate(row.booking_date) : ""}</td>
          <td>{[row.text, row.counterparty, row.reference].filter(Boolean).join(" · ")}</td>
          <td className="num num-end">{money(row.amount_rappen)}</td>
          <td className="num num-end">{money(row.balance_rappen)}</td>
          <td>
            {row.errors.length === 0
              ? <Badge variant="success">{t("rowValid")}</Badge>
              : row.errors.map((code) => <Badge key={code} variant="warning">{t(`rowErrors.${code}`)}</Badge>)}
          </td>
        </tr>
      ))}
      canImport={(preview) => preview.valid_count > 0 && (!issuesOf(preview) || acceptIssues)
        && !preview.rows.some((row) => row.errors.includes("year_missing"))}
      footerNote={() => t("fileNotStored")}
      importLabel={(preview) => t("importLabel", { count: preview.valid_count })}
    />
  );
}
