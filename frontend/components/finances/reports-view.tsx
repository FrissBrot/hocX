"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { AnnualAccountsDialog } from "@/components/finances/annual-accounts-dialog";
import { FinanceExportDialog } from "@/components/finances/finance-export-dialog";
import { KasseHeader } from "@/components/finances/kasse-header";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { HelpPopover } from "@/components/ui/help-popover";
import { LoadState } from "@/components/ui/load-state";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatTile, type StatTileDelta } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { Tabs } from "@/components/ui/tabs";
import { browserApiFetch } from "@/lib/api/client";
import { resolveActiveBook, withBook } from "@/lib/finances/book";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type {
  BalanceSheet,
  CashbookSummary,
  ConsolidatedBalanceSheet,
  ConsolidatedIncomeStatement,
  FinanceBook,
  FiscalYear,
  GroupReport,
  IncomeStatement,
  LiquidityTotal,
  ReportKpis,
  ReportRow,
  ReportSection,
} from "@/types/api";
import { swissDateToday } from "@/lib/utils/participant-membership";

type Props = {
  books: FinanceBook[];
  initialYears: FiscalYear[];
  initialBalanceSheet: BalanceSheet | null;
  initialIncomeStatement: IncomeStatement | null;
  initialLiquidity: LiquidityTotal | null;
  initialKpis: ReportKpis | null;
  currency: string;
  openFineCount: number | null;
};

const VIRTUAL_LABEL: Record<string, string> = {
  result: "reports.virtualResult",
  carryforward: "reports.virtualCarryforward",
  clearing_open: "reports.virtualClearing",
};

function todayISO(): string {
  return swissDateToday();
}

/** Standard-Stichtag eines Geschäftsjahres: heute im laufenden Jahr, sonst der letzte Tag. */
function defaultAsOf(year: FiscalYear | null): string {
  if (!year) return todayISO();
  return year.is_current ? todayISO() : year.end_date;
}

export function ReportsView({
  books,
  initialYears,
  initialBalanceSheet,
  initialIncomeStatement,
  initialLiquidity,
  initialKpis,
  currency,
  openFineCount,
}: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const bk = (path: string) => withBook(path, bookQ);
  const money = (rappen: number | null | undefined) =>
    rappen === null || rappen === undefined ? "–" : formatMoney(rappen / 100, currency, locale, { currencyFirst: true });

  const activeBooks = books.filter((book) => !book.is_archived);
  const activeBook = resolveActiveBook(books, bookQ);
  const showOverview = activeBooks.length > 1;

  const currentYear = initialYears.find((year) => year.is_current) ?? initialYears[0] ?? null;
  const [yearId, setYearId] = useState<string | null>(currentYear?.id ?? null);
  const selectedYear = useMemo(() => initialYears.find((year) => year.id === yearId) ?? currentYear, [initialYears, yearId, currentYear]);
  const [asOf, setAsOf] = useState<string>(initialKpis?.as_of ?? defaultAsOf(currentYear));
  const [kpis, setKpis] = useState<ReportKpis | null>(initialKpis);

  const [exportOpen, setExportOpen] = useState(false);
  const [annualOpen, setAnnualOpen] = useState(false);

  // Kennzahlen oben neu laden, wenn Jahr oder Stichtag wechseln (eine Quelle: /reports/kpis).
  useEffect(() => {
    let active = true;
    const query = `${yearId ? `?fiscal_year=${encodeURIComponent(yearId)}&` : "?"}date=${encodeURIComponent(asOf)}`;
    browserApiFetch<ReportKpis>(bk(`/api/finance/reports/kpis${query}`.replace("?&", "?")))
      .then((data) => {
        if (active) setKpis(data);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [yearId, asOf, bookQ]);

  const rowLabel = (row: ReportRow) => (row.is_virtual ? t(VIRTUAL_LABEL[row.name] ?? "reports.virtualResult") : row.name);
  const yearLabel = (year: FiscalYear) => `${year.label} (${t(year.status === "closed" ? "reports.yearClosed" : "reports.yearOpen")})`;

  function pickYear(year: FiscalYear | null) {
    setYearId(year?.id ?? null);
    setAsOf(defaultAsOf(year));
  }

  // Die Kacheln stehen in der Währung des Buchs (kpis.currency), nicht zwingend der Organisationswährung;
  // so stimmt das Symbol auch bei einem Fremdwährungsbuch.
  const kpiMoney = (rappen: number) => formatMoney(rappen / 100, kpis?.currency ?? currency, locale, { currencyFirst: true });
  const kpiSigned = (rappen: number) => (rappen > 0 ? `+ ${kpiMoney(rappen)}` : kpiMoney(rappen));

  // Ergebnis-Kachel: Vorjahresvergleich als farbiger Delta-Hinweis (Gewinn grün, Verlust rot) mit
  // Pfeil, wie im Mockup «Berichte». Ohne Vorjahr steht Gewinn/Verlust als Text. Keine neue Zahl –
  // nur die bereits geladenen Werte über die Standard-Delta-Darstellung der StatTile gezeigt.
  const resultDelta: StatTileDelta | null = kpis
    ? {
        text:
          kpis.prior_result_rappen != null
            ? t("reports.priorResult", { amount: kpiSigned(kpis.prior_result_rappen) })
            : t(kpis.result_rappen < 0 ? "reports.loss" : "reports.gain"),
        direction: kpis.result_rappen < 0 ? "down" : "up",
        tone: kpis.result_rappen < 0 ? "bad" : "good",
      }
    : null;

  const toolbar = (
    <div className="finance-report-toolbar">
      <button type="button" className="button-secondary" data-help-id="finances.reports_export" onClick={() => setExportOpen(true)}>
        {t("reports.exportAction")}
      </button>
      <button type="button" className="button-secondary" data-help-id="finances.reports_print" onClick={() => window.print()}>
        {t("reports.print")}
      </button>
      <button type="button" className="button-primary" data-help-id="finances.reports_annual" onClick={() => setAnnualOpen(true)}>
        {t("reports.createAnnual")}
      </button>
    </div>
  );

  return (
    <div className="finance-reports">
      <KasseHeader active="/finances/reports" showAccountsTab openCount={openFineCount} lead={t("reports.lead")} books={books} actions={toolbar} />

      <div className="finance-report-controls finance-report-topbar">
        {initialYears.length > 0 ? (
          <label className="field">
            <span className="field-label">{t("reports.fiscalYear")}</span>
            <SearchableSelect
              options={initialYears}
              getId={(year) => year.id}
              getLabel={yearLabel}
              value={yearId}
              onChange={pickYear}
            />
          </label>
        ) : null}
        <label className="field">
          <span className="field-label">{t("reports.asOf")}</span>
          <DateInput value={asOf} onChange={(value) => value && setAsOf(value)} />
        </label>
      </div>

      {kpis?.fiscal_year_is_closed ? (
        <StatusBanner tone="info" message={t("reports.closedBanner", { year: kpis.fiscal_year_label ?? selectedYear?.label ?? "" })} />
      ) : null}

      {kpis ? (
        <div className="finance-report-tiles finance-report-kpis">
          <StatTile label={t("reports.kpiAssets")} value={kpiMoney(kpis.assets_total_rappen)} hint={t("reports.kpiAssetsHint", { date: formatDate(kpis.as_of ?? asOf) })} />
          <StatTile
            label={t("reports.kpiResult", { year: kpis.fiscal_year_label ?? "" })}
            value={kpiSigned(kpis.result_rappen)}
            delta={resultDelta}
          />
          <StatTile label={t("reports.kpiLiquidity")} value={kpiMoney(kpis.liquidity_total_rappen)} hint={t("reports.kpiLiquidityHint")} />
        </div>
      ) : null}

      <Tabs
        tabs={[
          { id: "balance", label: t("reports.tabBalance"), content: <BalanceTab t={t} money={money} bk={bk} initial={initialBalanceSheet} asOf={asOf} rowLabel={rowLabel} /> },
          { id: "income", label: t("reports.tabIncome"), content: <IncomeTab t={t} money={money} bk={bk} initial={initialIncomeStatement} yearId={yearId} rowLabel={rowLabel} /> },
          { id: "groups", label: t("reports.tabGroups"), content: <GroupsTab t={t} money={money} bk={bk} yearId={yearId} /> },
          ...(showOverview ? [{ id: "overview", label: t("reports.tabOverview"), content: <OverviewTab t={t} money={money} initialLiquidity={initialLiquidity} /> }] : []),
        ]}
      />

      {exportOpen ? (
        <FinanceExportDialog
          open={exportOpen}
          onClose={() => setExportOpen(false)}
          book={activeBook}
          bookQ={bookQ}
          years={initialYears}
          yearId={yearId}
          asOf={asOf}
        />
      ) : null}
      {annualOpen ? (
        <AnnualAccountsDialog
          open={annualOpen}
          onClose={() => setAnnualOpen(false)}
          book={activeBook}
          yearId={yearId}
          yearLabel={selectedYear?.label ?? null}
          asOf={asOf}
        />
      ) : null}
    </div>
  );
}

type Money = (rappen: number | null | undefined) => string;
type TFunc = (key: string, values?: Record<string, string | number>) => string;

function SectionTable({
  section,
  money,
  heading,
  totalLabel,
  colLabel,
  rowLabel,
  withPrior,
  priorHeading,
}: {
  section: ReportSection;
  money: Money;
  heading: string;
  totalLabel: string;
  colLabel: string;
  rowLabel: (row: ReportRow) => string;
  withPrior?: boolean;
  priorHeading?: string;
}) {
  const columns = withPrior
    ? [heading, { key: "amount", label: colLabel, numeric: true }, { key: "prior", label: priorHeading ?? "", numeric: true }]
    : [heading, { key: "amount", label: colLabel, numeric: true }];
  return (
    <DataTable columns={columns} emptyMessage="–">
      {section.rows.map((row, index) => (
        <tr key={row.account_id ?? `v-${index}`} className={row.is_group ? "finance-report-group" : undefined}>
          <td>
            {row.number ? <span className="finance-category-number num">{row.number}</span> : null}
            {rowLabel(row)}
          </td>
          <td className="num num-end">{money(row.amount_rappen)}</td>
          {withPrior ? <td className="num num-end muted">{row.prior_rappen == null ? "" : money(row.prior_rappen)}</td> : null}
        </tr>
      ))}
      <tr className="finance-report-total">
        <td>{totalLabel}</td>
        <td className="num num-end">{money(section.total_rappen)}</td>
        {withPrior ? <td className="num num-end muted">{section.prior_total_rappen == null ? "" : money(section.prior_total_rappen)}</td> : null}
      </tr>
    </DataTable>
  );
}

function BalanceTab({
  t,
  money,
  bk,
  initial,
  asOf,
  rowLabel,
}: {
  t: TFunc;
  money: Money;
  bk: (path: string) => string;
  initial: BalanceSheet | null;
  asOf: string;
  rowLabel: (row: ReportRow) => string;
}) {
  const [sheet, setSheet] = useState<BalanceSheet | null>(initial);

  useEffect(() => {
    let active = true;
    const path = asOf ? bk(`/api/finance/reports/balance-sheet?date=${encodeURIComponent(asOf)}`) : bk("/api/finance/reports/balance-sheet");
    browserApiFetch<BalanceSheet>(path)
      .then((data) => {
        if (active) setSheet(data);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asOf]);

  return (
    <div className="finance-report-panel">
      {!sheet ? (
        <p className="muted">{t("reports.empty")}</p>
      ) : sheet.assets.rows.length === 0 && sheet.liabilities.rows.length === 0 ? (
        <StatusBanner tone="neutral" message={t("reports.emptyBook")} />
      ) : (
        <>
          {/* «Bilanz geht nicht auf»: roter Hinweis mit Differenz (Mockup «Berichte», Zustände). */}
          {!sheet.balanced ? <StatusBanner tone="error" message={`${t("reports.unbalanced")} ${money(sheet.difference_rappen)}`} /> : null}
          <div className="finance-report-grid">
            <SectionTable section={sheet.assets} money={money} heading={t("reports.assets")} totalLabel={t("reports.assetsTotal")} colLabel={t("colAmount")} rowLabel={rowLabel} />
            <SectionTable section={sheet.liabilities} money={money} heading={t("reports.liabilities")} totalLabel={t("reports.liabilitiesTotal")} colLabel={t("colAmount")} rowLabel={rowLabel} />
          </div>
        </>
      )}
    </div>
  );
}

function IncomeTab({
  t,
  money,
  bk,
  initial,
  yearId,
  rowLabel,
}: {
  t: TFunc;
  money: Money;
  bk: (path: string) => string;
  initial: IncomeStatement | null;
  yearId: string | null;
  rowLabel: (row: ReportRow) => string;
}) {
  const [report, setReport] = useState<IncomeStatement | null>(initial);

  useEffect(() => {
    let active = true;
    const path = yearId ? bk(`/api/finance/reports/income-statement?fiscal_year=${encodeURIComponent(yearId)}`) : bk("/api/finance/reports/income-statement");
    browserApiFetch<IncomeStatement>(path)
      .then((data) => {
        if (active) setReport(data);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [yearId]);

  return (
    <div className="finance-report-panel">
      {!report ? (
        <p className="muted">{t("reports.empty")}</p>
      ) : report.income.rows.length === 0 && report.expense.rows.length === 0 ? (
        <StatusBanner tone="neutral" message={t("reports.emptyBook")} />
      ) : (
        <div className="finance-report-grid">
          <SectionTable section={report.income} money={money} heading={t("reports.income")} totalLabel={t("reports.incomeTotal")} colLabel={t("colAmount")} rowLabel={rowLabel} withPrior={report.prior_label != null} priorHeading={report.prior_label ?? ""} />
          <SectionTable section={report.expense} money={money} heading={t("reports.expense")} totalLabel={t("reports.expenseTotal")} colLabel={t("colAmount")} rowLabel={rowLabel} withPrior={report.prior_label != null} priorHeading={report.prior_label ?? ""} />
        </div>
      )}
    </div>
  );
}

type GroupAccount = { id: string; number: string | null; name: string; is_group: boolean };

function GroupsTab({ t, money, bk, yearId }: { t: TFunc; money: Money; bk: (path: string) => string; yearId: string | null }) {
  const [groups, setGroups] = useState<GroupAccount[]>([]);
  const [groupId, setGroupId] = useState<string | null>(null);
  const [report, setReport] = useState<GroupReport | null>(null);

  useEffect(() => {
    browserApiFetch<{ accounts: GroupAccount[] }>(bk("/api/finance/ledger-accounts"))
      .then((data) => {
        const onlyGroups = (data?.accounts ?? []).filter((account) => account.is_group);
        setGroups(onlyGroups);
        setGroupId((current) => current ?? onlyGroups[0]?.id ?? null);
      })
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!groupId) {
      setReport(null);
      return;
    }
    const query = yearId ? `?fiscal_year=${encodeURIComponent(yearId)}` : "";
    browserApiFetch<GroupReport>(bk(`/api/finance/reports/group/${groupId}${query}`)).then(setReport).catch(() => setReport(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [groupId, yearId]);

  if (groups.length === 0) return <p className="muted">{t("reports.noGroups")}</p>;

  return (
    <div className="finance-report-panel">
      <div className="finance-report-controls">
        <label className="field">
          <span className="field-label">{t("reports.group")}</span>
          <SearchableSelect
            options={groups}
            getId={(group) => group.id}
            getLabel={(group) => `${group.number ? `${group.number} ` : ""}${group.name}`}
            value={groupId}
            onChange={(group) => setGroupId(group?.id ?? null)}
          />
        </label>
      </div>
      {!report ? (
        <p className="muted">{t("reports.empty")}</p>
      ) : (
        <DataTable columns={[t("reports.account"), { key: "amount", label: t("colAmount"), numeric: true }]} emptyMessage="–">
          {report.rows.map((row) => (
            <tr key={row.account_id}>
              <td>
                {row.number ? <span className="finance-category-number num">{row.number}</span> : null}
                {row.name}
              </td>
              <td className="num num-end">{money(row.amount_rappen)}</td>
            </tr>
          ))}
          <tr className="finance-report-total">
            <td>
              {report.group.number ? <span className="finance-category-number num">{report.group.number}</span> : null}
              {report.group.name}
            </td>
            <td className="num num-end">{money(report.total_rappen)}</td>
          </tr>
        </DataTable>
      )}
    </div>
  );
}

/** Gleiches Datum ein Jahr früher/später (29.02. -> 28.02.), ISO JJJJ-MM-TT; für den Vorjahresvergleich. */
export function shiftYear(iso: string, years: number): string {
  const [y, m, d] = iso.split("-").map(Number);
  const year = y + years;
  const lastDay = new Date(Date.UTC(year, m, 0)).getUTCDate();
  return `${String(year).padStart(4, "0")}-${String(m).padStart(2, "0")}-${String(Math.min(d, lastDay)).padStart(2, "0")}`;
}

function yearStartISO(): string {
  return `${new Date().getFullYear()}-01-01`;
}

function CashbooksBesideTable({ t, money, cashbooks }: { t: TFunc; money: Money; cashbooks: CashbookSummary[] }) {
  if (cashbooks.length === 0) return null;
  return (
    <>
      <h3 className="finance-report-subtitle">{t("reports.cashbooksBeside")}</h3>
      <DataTable
        columns={[
          t("reports.book"),
          { key: "income", label: t("periodIncome"), numeric: true },
          { key: "expense", label: t("periodExpenses"), numeric: true },
          { key: "net", label: t("reports.result"), numeric: true },
        ]}
      >
        {cashbooks.map((book) => (
          <tr key={book.book_id}>
            <td>{book.book_name}</td>
            <td className="num num-end">{money(book.income_rappen)}</td>
            <td className="num num-end">{money(book.expense_rappen)}</td>
            <td className="num num-end">{money(book.net_rappen)}</td>
          </tr>
        ))}
      </DataTable>
    </>
  );
}

function OverviewTab({ t, money, initialLiquidity }: { t: TFunc; money: Money; initialLiquidity: LiquidityTotal | null }) {
  const [consolidated, setConsolidated] = useState<ConsolidatedBalanceSheet | null>(null);
  const [income, setIncome] = useState<ConsolidatedIncomeStatement | null>(null);
  // Design 1.19 Nr. 93: Laden/Fehler sichtbar statt «Noch keine Daten»; Vorjahr als eigene Spalte (gleicher Zeitraum ein Jahr früher)
  const [incomeState, setIncomeState] = useState<"loading" | "failed" | "ready">("loading");
  const [showPrior, setShowPrior] = useState(false);
  const [prior, setPrior] = useState<ConsolidatedIncomeStatement | null>(null);
  const [from, setFrom] = useState(yearStartISO);
  const [to, setTo] = useState(todayISO);

  useEffect(() => {
    browserApiFetch<ConsolidatedBalanceSheet>("/api/finance/reports/consolidated/balance-sheet").then(setConsolidated).catch(() => setConsolidated(null));
  }, []);

  const incomeSeq = useRef(0);
  async function loadIncome(nextFrom: string, nextTo: string, withPrior = showPrior) {
    if (!nextFrom || !nextTo || nextTo < nextFrom) return;
    const seq = ++incomeSeq.current;
    const path = (start: string, end: string) =>
      `/api/finance/reports/consolidated/income-statement?from=${encodeURIComponent(start)}&to=${encodeURIComponent(end)}`;
    setIncomeState("loading");
    try {
      const [current, previous] = await Promise.all([
        browserApiFetch<ConsolidatedIncomeStatement>(path(nextFrom, nextTo)),
        withPrior ? browserApiFetch<ConsolidatedIncomeStatement>(path(shiftYear(nextFrom, -1), shiftYear(nextTo, -1))) : Promise.resolve(null),
      ]);
      if (seq !== incomeSeq.current) return;
      setIncome(current ?? null);
      setPrior(previous ?? null);
      setIncomeState(current ? "ready" : "failed");
    } catch {
      if (seq === incomeSeq.current) setIncomeState("failed");
    }
  }

  useEffect(() => {
    void loadIncome(from, to);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const priorOf = (bookId: string) => prior?.books.find((book) => book.book_id === bookId)?.net_rappen ?? null;
  const incomeEmpty = income !== null
    && income.books.every((book) => book.income_rappen === 0 && book.expense_rappen === 0)
    && income.cashbooks.every((book) => book.income_rappen === 0 && book.expense_rappen === 0)
    && !income.internal_transfer_rappen;
  const scopeHint = income && income.cashbooks.length > 0 ? t("reports.scopeDoubleBooks") : t("reports.scopeAllBooks");

  return (
    <div className="finance-report-panel">
      <p className="finance-report-note">{t("reports.notAudited")}</p>
      {initialLiquidity ? (
        <section>
          <h2 className="section-title">{t("reports.liquidity")}</h2>
          <DataTable columns={[t("reports.book"), { key: "amount", label: t("colAmount"), numeric: true }]}>
            {initialLiquidity.books.map((book) => (
              <tr key={book.book_id}>
                <td>{book.book_name}</td>
                <td className="num num-end">{money(book.balance_rappen)}</td>
              </tr>
            ))}
            <tr className="finance-report-total">
              <td>{t("reports.liquidityTotal")}</td>
              <td className="num num-end">{money(initialLiquidity.total_rappen)}</td>
            </tr>
          </DataTable>
        </section>
      ) : null}
      {consolidated ? (
        <section>
          <h2 className="section-title">{t("reports.consolidated")}</h2>
          <div className="finance-report-tiles">
            <StatTile label={t("reports.assets")} value={money(consolidated.assets_total_rappen)} />
            <StatTile label={t("reports.liabilities")} value={money(consolidated.liabilities_total_rappen)} />
          </div>
          {consolidated.internal_transfer_rappen ? (
            <p className="muted">{t("reports.internalTransfers")} {money(consolidated.internal_transfer_rappen)}</p>
          ) : null}
          <CashbooksBesideTable t={t} money={money} cashbooks={consolidated.cashbooks} />
        </section>
      ) : null}
      <section className="finance-consolidated">
        <h2 className="section-title">{t("reports.consolidatedIncome")}</h2>
        <div className="finance-report-controls">
          <label className="field">
            <span className="field-label">{t("reports.from")}</span>
            <DateInput value={from} onChange={(value) => { setFrom(value); if (value) void loadIncome(value, to); }} />
          </label>
          <label className="field">
            <span className="field-label">{t("reports.to")}</span>
            <DateInput value={to} onChange={(value) => { setTo(value); if (value) void loadIncome(from, value); }} />
          </label>
          <Switch
            className="finance-consolidated-prior"
            checked={showPrior}
            onChange={(next) => { setShowPrior(next); void loadIncome(from, to, next); }}
            label={t("reports.showPrior")}
          />
        </div>
        {incomeState !== "ready" || !income ? (
          <LoadState failed={incomeState === "failed" ? t("reports.consolidatedFailed") : false} onRetry={() => void loadIncome(from, to)} />
        ) : incomeEmpty ? (
          <StatusBanner tone="neutral" title={t("reports.consolidatedEmptyTitle")} message={t("reports.consolidatedEmptyHint")} />
        ) : (
          <>
            <div className="finance-report-tiles">
              <StatTile label={t("reports.income")} value={money(income.income_total_rappen)} hint={scopeHint} />
              <StatTile label={t("reports.expense")} value={money(income.expense_total_rappen)} hint={scopeHint} />
              <StatTile
                label={t("reports.result")}
                value={money(income.result_total_rappen)}
                hint={showPrior && prior ? t("reports.priorHint", { amount: money(prior.result_total_rappen) }) : scopeHint}
              />
            </div>
            {income.books.length > 0 ? (
              <DataTable
                columns={[
                  t("reports.book"),
                  { key: "income", label: t("reports.income"), numeric: true },
                  { key: "expense", label: t("reports.expense"), numeric: true },
                  { key: "net", label: t("reports.result"), numeric: true },
                  ...(showPrior && prior ? [{ key: "prior", label: t("reports.priorColumn"), numeric: true }] : []),
                ]}
              >
                {income.books.map((book) => (
                  <tr key={book.book_id}>
                    <td>
                      <span className="finance-consolidated-book">
                        <strong>{book.book_name}</strong>
                        <span className="muted">{t("reports.methodDouble")}</span>
                      </span>
                    </td>
                    <td className="num num-end">{money(book.income_rappen)}</td>
                    <td className="num num-end">{money(book.expense_rappen)}</td>
                    <td className="num num-end"><strong>{money(book.net_rappen)}</strong></td>
                    {showPrior && prior ? <td className="num num-end">{money(priorOf(book.book_id))}</td> : null}
                  </tr>
                ))}
                <tr className="finance-report-total">
                  <td>{t("reports.consolidatedTotal")}</td>
                  <td className="num num-end">{money(income.income_total_rappen)}</td>
                  <td className="num num-end">{money(income.expense_total_rappen)}</td>
                  <td className="num num-end">{money(income.result_total_rappen)}</td>
                  {showPrior && prior ? <td className="num num-end">{money(prior.result_total_rappen)}</td> : null}
                </tr>
              </DataTable>
            ) : null}
            <div className="finance-consolidated-transfers">
              <span className="finance-consolidated-transfers-label">
                <strong>{t("reports.internalTransfersRow")}</strong>
                <HelpPopover topic={t("reports.internalTransfersTopic")} docs={{ page: "finanzen", anchor: "umbuchung" }}>
                  {t("reports.internalTransfersHelp")}
                </HelpPopover>
              </span>
              <strong className="num">{money(income.internal_transfer_rappen ?? 0)}</strong>
            </div>
            <CashbooksBesideTable t={t} money={money} cashbooks={income.cashbooks} />
            {income.cashbooks.length > 0 && income.books.length > 0 ? <p className="field-help">{t("reports.mixedMethodsNote")}</p> : null}
          </>
        )}
      </section>
    </div>
  );
}
