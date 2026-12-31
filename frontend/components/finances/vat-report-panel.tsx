"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { financeErrorMessage } from "@/components/finances/finance-errors";
import { ratePercent } from "@/components/finances/vat-format";
import { vatPeriodRange, type VatPeriodKind } from "@/components/finances/vat-period";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Select } from "@/components/ui/select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate, formatMoney } from "@/lib/utils/format";
import { useToast } from "@/contexts/toast-context";
import type { VatReport } from "@/types/api";

/**
 * Kasse › Rechnungen › MWST (1.19): MWST je Satz im Quartal, Semester oder frei gewählten Zeitraum.
 * Alle Beträge rechnet der Server (Rechnungen nach Rechnungsdatum, Gutschriften/Storno nach ihrem Datum);
 * hier wird nur angezeigt. Keine MWST-Abrechnung.
 */
export function VatReportPanel({ bk, currency }: { bk: (path: string) => string; currency: string }) {
  const t = useTranslations("finances.invoices.vatReport");
  const tf = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const money = (rp: number) => formatMoney(rp / 100, currency, locale, { currencyFirst: true });

  const today = new Date();
  const thisYear = today.getFullYear();
  const [kind, setKind] = useState<VatPeriodKind>("quarter");
  const [year, setYear] = useState(thisYear);
  const [quarter, setQuarter] = useState(Math.floor(today.getMonth() / 3) + 1);
  const [semester, setSemester] = useState(today.getMonth() < 6 ? 1 : 2);
  const [freeFrom, setFreeFrom] = useState(`${thisYear}-01-01`);
  const [freeTo, setFreeTo] = useState(`${thisYear}-12-31`);
  const [report, setReport] = useState<VatReport | null>(null);
  const [loading, setLoading] = useState(false);

  const range = useMemo(
    () => vatPeriodRange({ kind, year, quarter, semester, from: freeFrom, to: freeTo }),
    [kind, year, quarter, semester, freeFrom, freeTo]
  );

  const load = useCallback(async () => {
    if (!range) return;
    setLoading(true);
    try {
      const params = new URLSearchParams({ from: range.from, to: range.to });
      const data = await browserApiFetch<VatReport>(bk(`/api/finance/invoices/vat-report?${params.toString()}`));
      setReport(data ?? null);
    } catch (error) {
      showToast(financeErrorMessage(error, tf, "invoices.vatReport.loadFailed"), "error");
    } finally {
      setLoading(false);
    }
  }, [bk, range, showToast, tf]);

  useEffect(() => {
    void load();
  }, [load]);

  const years = [thisYear + 1, thisYear, thisYear - 1, thisYear - 2, thisYear - 3, thisYear - 4];
  const rateLabel = (rateBp: number | null) => (rateBp === null ? t("withoutVat") : `${ratePercent(rateBp)} %`);

  return (
    <section className="panel invoice-vat-report" aria-label={t("title")} data-help-id="finances.invoices.vat_report">
      <h2 className="invoice-detail-subtitle">{t("title")}</h2>
      <p className="muted">{t("lead")}</p>
      <div className="invoice-vat-report-filters">
        <FilterTabs<VatPeriodKind>
          options={[
            { value: "quarter", label: t("quarter") },
            { value: "semester", label: t("semester") },
            { value: "year", label: t("year") },
            { value: "free", label: t("free") },
          ]}
          value={kind}
          onChange={setKind}
          ariaLabel={t("periodAria")}
        />
        {kind !== "free" ? (
          <label className="field-stack">
            <span className="field-label">{t("year")}</span>
            <Select value={String(year)} onChange={(e) => setYear(Number(e.target.value))}>
              {years.map((y) => (
                <option key={y} value={y}>
                  {y}
                </option>
              ))}
            </Select>
          </label>
        ) : null}
        {kind === "quarter" ? (
          <label className="field-stack">
            <span className="field-label">{t("quarter")}</span>
            <Select value={String(quarter)} onChange={(e) => setQuarter(Number(e.target.value))}>
              {[1, 2, 3, 4].map((q) => (
                <option key={q} value={q}>
                  {t("quarterOption", { n: q })}
                </option>
              ))}
            </Select>
          </label>
        ) : null}
        {kind === "semester" ? (
          <label className="field-stack">
            <span className="field-label">{t("semester")}</span>
            <Select value={String(semester)} onChange={(e) => setSemester(Number(e.target.value))}>
              {[1, 2].map((n) => (
                <option key={n} value={n}>
                  {t("semesterOption", { n })}
                </option>
              ))}
            </Select>
          </label>
        ) : null}
        {kind === "free" ? (
          <>
            <label className="field-stack">
              <span className="field-label">{t("from")}</span>
              <DateInput value={freeFrom} onChange={setFreeFrom} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("to")}</span>
              <DateInput value={freeTo} onChange={setFreeTo} />
            </label>
          </>
        ) : null}
      </div>
      {range ? (
        <p className="field-help">{t("rangeLine", { from: formatDate(range.from), to: formatDate(range.to) })}</p>
      ) : (
        <p className="field-help">{t("rangeInvalid")}</p>
      )}

      {report?.settled_until ? (
        <StatusBanner tone="info" title={t("settledUntilTitle", { date: formatDate(report.settled_until) })}
          message={range && range.from <= report.settled_until ? t("settledUntilInRange") : t("settledUntilBefore")} />
      ) : null}
      {report ? (
        <section className="finance-invoices-tiles invoice-vat-report-tiles" aria-label={t("tilesAria")}>
          <StatTile label={t("net")} value={money(report.net_rappen)}
            hint={t("counts", { invoices: report.invoice_count, credits: report.credit_count })} />
          <StatTile label={t("vatOwed")} value={money(report.vat_rappen)} />
          {report.input_vat_rappen != null ? (
            <>
              <StatTile label={t("inputVat")} value={money(report.input_vat_rappen)} />
              <StatTile label={t("difference")} value={money(report.vat_rappen - report.input_vat_rappen)} hint={t("differenceHint")} />
            </>
          ) : (
            <StatTile label={t("total")} value={money(report.total_rappen)} />
          )}
        </section>
      ) : null}

      <DataTable
        columns={[
          t("colRate"),
          { key: "net", label: t("colNet"), numeric: true },
          { key: "vat", label: t("colVat"), numeric: true },
          { key: "total", label: t("colTotal"), numeric: true },
          { key: "credited", label: t("colCredited"), numeric: true },
        ]}
        emptyMessage={loading ? t("loading") : t("empty")}
      >
        {(report?.rows ?? []).map((row) => (
          <tr key={row.rate_bp ?? "none"}>
            <td>{rateLabel(row.rate_bp)}</td>
            <td className="num num-end">{money(row.net_rappen)}</td>
            <td className="num num-end">{money(row.vat_rappen)}</td>
            <td className="num num-end">{money(row.net_rappen + row.vat_rappen)}</td>
            <td className="num num-end">{money(row.credited_net_rappen + row.credited_vat_rappen)}</td>
          </tr>
        ))}
        {report && report.rows.length > 0 ? (
          <tr className="finance-report-total">
            <td>{t("sum")}</td>
            <td className="num num-end">{money(report.net_rappen)}</td>
            <td className="num num-end">{money(report.vat_rappen)}</td>
            <td className="num num-end">{money(report.total_rappen)}</td>
            <td className="num num-end">
              {money(report.rows.reduce((sum, row) => sum + row.credited_net_rappen + row.credited_vat_rappen, 0))}
            </td>
          </tr>
        ) : null}
      </DataTable>
      <p className="field-help">{t("rules")}</p>
      <p className="field-help">{t("noFiling")}</p>
    </section>
  );
}
