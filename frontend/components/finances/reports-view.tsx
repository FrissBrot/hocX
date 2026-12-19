"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { KasseHeader } from "@/components/finances/kasse-header";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatTile } from "@/components/ui/stat-tile";
import { Tabs } from "@/components/ui/tabs";
import { browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { formatMoney } from "@/lib/utils/format";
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
  ReportRow,
  ReportSection,
} from "@/types/api";

type Props = {
  books: FinanceBook[];
  initialYears: FiscalYear[];
  initialBalanceSheet: BalanceSheet | null;
  initialIncomeStatement: IncomeStatement | null;
  initialLiquidity: LiquidityTotal | null;
  currency: string;
  openFineCount: number | null;
};

const VIRTUAL_LABEL: Record<string, string> = {
  result: "reports.virtualResult",
  carryforward: "reports.virtualCarryforward",
  clearing_open: "reports.virtualClearing",
};

export function ReportsView({
  books,
  initialYears,
  initialBalanceSheet,
  initialIncomeStatement,
  initialLiquidity,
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
  const showOverview = activeBooks.length > 1;

  const rowLabel = (row: ReportRow) => (row.is_virtual ? t(VIRTUAL_LABEL[row.name] ?? "reports.virtualResult") : row.name);

  return (
    <div className="finance-reports">
      <KasseHeader active="/finances/reports" showAccountsTab openCount={openFineCount} lead={t("reports.lead")} books={books} />
      <Tabs
        tabs={[
          { id: "balance", label: t("reports.tabBalance"), content: <BalanceTab t={t} money={money} bk={bk} initial={initialBalanceSheet} rowLabel={rowLabel} /> },
          { id: "income", label: t("reports.tabIncome"), content: <IncomeTab t={t} money={money} bk={bk} initial={initialIncomeStatement} years={initialYears} rowLabel={rowLabel} /> },
          { id: "groups", label: t("reports.tabGroups"), content: <GroupsTab t={t} money={money} bk={bk} years={initialYears} /> },
          ...(showOverview ? [{ id: "overview", label: t("reports.tabOverview"), content: <OverviewTab t={t} money={money} initialLiquidity={initialLiquidity} /> }] : []),
        ]}
      />
    </div>
  );
}

type Money = (rappen: number | null | undefined) => string;
type TFunc = (key: string) => string;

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
  rowLabel,
}: {
  t: TFunc;
  money: Money;
  bk: (path: string) => string;
  initial: BalanceSheet | null;
  rowLabel: (row: ReportRow) => string;
}) {
  const [date, setDate] = useState(initial?.as_of ?? "");
  const [sheet, setSheet] = useState<BalanceSheet | null>(initial);

  async function load(nextDate: string) {
    const path = nextDate ? bk(`/api/finance/reports/balance-sheet?date=${encodeURIComponent(nextDate)}`) : bk("/api/finance/reports/balance-sheet");
    setSheet(await browserApiFetch<BalanceSheet>(path));
  }

  return (
    <div className="finance-report-panel">
      <div className="finance-report-controls">
        <label className="field">
          <span className="field-label">{t("reports.asOf")}</span>
          <DateInput
            value={date}
            onChange={(value) => {
              setDate(value);
              if (value) void load(value);
            }}
          />
        </label>
      </div>
      {!sheet ? (
        <p className="muted">{t("reports.empty")}</p>
      ) : (
        <>
          {!sheet.balanced ? (
            <p className="finance-report-warning" role="status">
              {t("reports.unbalanced")} {money(sheet.difference_rappen)}
            </p>
          ) : null}
          {sheet.is_closed ? <p className="muted">{t("reports.closedYear")}</p> : null}
          <div className="finance-report-tiles">
            <StatTile label={t("reports.assets")} value={money(sheet.assets_total_rappen)} />
            <StatTile label={t("reports.liabilities")} value={money(sheet.liabilities_total_rappen)} />
            <StatTile label={t("reports.result")} value={money(sheet.result_current_rappen)} />
          </div>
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
  years,
  rowLabel,
}: {
  t: TFunc;
  money: Money;
  bk: (path: string) => string;
  initial: IncomeStatement | null;
  years: FiscalYear[];
  rowLabel: (row: ReportRow) => string;
}) {
  const current = years.find((year) => year.is_current) ?? years[0] ?? null;
  const [yearId, setYearId] = useState<string | null>(current?.id ?? null);
  const [report, setReport] = useState<IncomeStatement | null>(initial);

  async function load(id: string | null) {
    const path = id ? bk(`/api/finance/reports/income-statement?fiscal_year=${encodeURIComponent(id)}`) : bk("/api/finance/reports/income-statement");
    setReport(await browserApiFetch<IncomeStatement>(path));
  }

  return (
    <div className="finance-report-panel">
      <div className="finance-report-controls">
        <label className="field">
          <span className="field-label">{t("reports.fiscalYear")}</span>
          <SearchableSelect
            options={years}
            getId={(year) => year.id}
            getLabel={(year) => year.label}
            value={yearId}
            onChange={(year) => {
              setYearId(year?.id ?? null);
              void load(year?.id ?? null);
            }}
          />
        </label>
      </div>
      {!report ? (
        <p className="muted">{t("reports.empty")}</p>
      ) : (
        <>
          <div className="finance-report-tiles">
            <StatTile label={t("reports.income")} value={money(report.income.total_rappen)} />
            <StatTile label={t("reports.expense")} value={money(report.expense.total_rappen)} />
            <StatTile label={t("reports.result")} value={money(report.result_rappen)} />
          </div>
          <div className="finance-report-grid">
            <SectionTable section={report.income} money={money} heading={t("reports.income")} totalLabel={t("reports.incomeTotal")} colLabel={t("colAmount")} rowLabel={rowLabel} withPrior={report.prior_label != null} priorHeading={report.prior_label ?? ""} />
            <SectionTable section={report.expense} money={money} heading={t("reports.expense")} totalLabel={t("reports.expenseTotal")} colLabel={t("colAmount")} rowLabel={rowLabel} withPrior={report.prior_label != null} priorHeading={report.prior_label ?? ""} />
          </div>
        </>
      )}
    </div>
  );
}

type GroupAccount = { id: string; number: string | null; name: string; is_group: boolean };

function GroupsTab({ t, money, bk, years }: { t: TFunc; money: Money; bk: (path: string) => string; years: FiscalYear[] }) {
  const current = years.find((year) => year.is_current) ?? years[0] ?? null;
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
    const query = current ? `?fiscal_year=${encodeURIComponent(current.id)}` : "";
    browserApiFetch<GroupReport>(bk(`/api/finance/reports/group/${groupId}${query}`)).then(setReport).catch(() => setReport(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [groupId]);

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

function yearStartISO(): string {
  return `${new Date().getFullYear()}-01-01`;
}

function todayISO(): string {
  return new Date().toISOString().slice(0, 10);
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
  const [from, setFrom] = useState(yearStartISO);
  const [to, setTo] = useState(todayISO);

  useEffect(() => {
    browserApiFetch<ConsolidatedBalanceSheet>("/api/finance/reports/consolidated/balance-sheet").then(setConsolidated).catch(() => setConsolidated(null));
  }, []);

  async function loadIncome(nextFrom: string, nextTo: string) {
    if (!nextFrom || !nextTo || nextTo < nextFrom) return;
    const query = `?from=${encodeURIComponent(nextFrom)}&to=${encodeURIComponent(nextTo)}`;
    setIncome(await browserApiFetch<ConsolidatedIncomeStatement>(`/api/finance/reports/consolidated/income-statement${query}`).catch(() => null));
  }

  useEffect(() => {
    void loadIncome(from, to);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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
      <section>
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
        </div>
        {!income ? (
          <p className="muted">{t("reports.empty")}</p>
        ) : (
          <>
            <div className="finance-report-tiles">
              <StatTile label={t("reports.income")} value={money(income.income_total_rappen)} />
              <StatTile label={t("reports.expense")} value={money(income.expense_total_rappen)} />
              <StatTile label={t("reports.result")} value={money(income.result_total_rappen)} />
            </div>
            {income.internal_transfer_rappen ? (
              <p className="muted">{t("reports.internalTransfers")} {money(income.internal_transfer_rappen)}</p>
            ) : null}
            {income.books.length > 0 ? (
              <DataTable
                columns={[
                  t("reports.book"),
                  { key: "income", label: t("reports.income"), numeric: true },
                  { key: "expense", label: t("reports.expense"), numeric: true },
                  { key: "net", label: t("reports.result"), numeric: true },
                ]}
              >
                {income.books.map((book) => (
                  <tr key={book.book_id}>
                    <td>{book.book_name}</td>
                    <td className="num num-end">{money(book.income_rappen)}</td>
                    <td className="num num-end">{money(book.expense_rappen)}</td>
                    <td className="num num-end">{money(book.net_rappen)}</td>
                  </tr>
                ))}
              </DataTable>
            ) : (
              <p className="muted">{t("reports.empty")}</p>
            )}
            <CashbooksBesideTable t={t} money={money} cashbooks={income.cashbooks} />
          </>
        )}
      </section>
    </div>
  );
}
