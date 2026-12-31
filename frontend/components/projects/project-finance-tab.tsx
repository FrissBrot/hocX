"use client";

import "@/app/styles/finances.css";

import Link from "next/link";
import type { Route } from "next";
import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ProjectBillingView } from "@/components/finances/project-billing-view";
import { DataTable } from "@/components/ui/data-table";
import { LoadState } from "@/components/ui/load-state";
import { Select } from "@/components/ui/select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { FinanceBook } from "@/types/api";

import type { ProjectAccess, ProjectRead } from "./types";

type EventBudget = {
  event_id: string;
  event_title: string | null;
  event_date: string | null;
  income_budget_rappen: number;
  expense_budget_rappen: number;
  over_count: number;
};

type FinanceAccount = {
  account_id: string;
  number: string | null;
  name: string | null;
  kind: string;
  is_group: boolean;
  budget_rappen: number | null;
  actual_rappen: number;
};

/** GET /api/finance/projects/{id}/financials (1.19 P3) - Beträge in Rappen, gerechnet vom Backend. */
export type ProjectFinancials = {
  book_id: string | null;
  currency: string;
  fiscal_year_label: string | null;
  fiscal_year_closed: boolean;
  event_budgets: EventBudget[];
  direct_budget_rappen: number | null;
  direct_expense_actual_rappen: number;
  direct_remaining_rappen: number | null;
  income_budget_rappen: number;
  expense_budget_rappen: number;
  result_budget_rappen: number;
  income_actual_rappen: number;
  expense_actual_rappen: number;
  result_actual_rappen: number;
  line_count: number;
  accounts: FinanceAccount[];
  unassigned_line_count: number;
  conflicting_line_count: number;
  hidden_event_budget_count: number;
};

type FinanceLine = {
  entry_id: string;
  entry_number: number | null;
  entry_date: string;
  description: string;
  account_number: string | null;
  account_name: string | null;
  signed_rappen: number;
  event_title: string | null;
};

const LINE_PAGE = 50;

/**
 * Projektakte, Reiter «Finanzen» (Brief 78): Budget gegen Ist aus der Kostenstelle (P3, nur mit Buchhaltung) und
 * darunter die eingebettete Nachkalkulation mit Positionen von Hand und «Verrechnen» (P8, Kasse › Projekte
 * verrechnen) mit fest gewähltem Projekt. Eine Zahlenquelle: das Ist kommt nur aus Buchungen mit diesem Projekt.
 */
export function ProjectFinanceTab({ project, access, currency }: { project: ProjectRead; access: ProjectAccess; currency: string }) {
  const t = useTranslations("projects");
  const locale = useLocale();
  const money = (rappen: number | null | undefined) => (rappen == null ? "–" : formatMoney(rappen / 100, currency, locale, { currencyFirst: true }));
  const [books, setBooks] = useState<FinanceBook[]>([]);
  const [bookId, setBookId] = useState<string>("");
  const [data, setData] = useState<ProjectFinancials | null>(null);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);
  const [lines, setLines] = useState<FinanceLine[]>([]);
  const [hasMore, setHasMore] = useState(false);

  useEffect(() => {
    browserApiFetch<FinanceBook[]>("/api/finance/books").then((rows) => setBooks(rows ?? [])).catch(() => setBooks([]));
  }, []);

  useEffect(() => {
    if (!access.accounting) return;
    const controller = new AbortController();
    const query = bookId ? `?book=${encodeURIComponent(bookId)}` : "";
    setFailed(false);
    setData(null);
    browserApiFetch<ProjectFinancials>(`/api/finance/projects/${project.id}/financials${query}`, { signal: controller.signal })
      .then((result) => setData(result ?? null))
      .catch((error: unknown) => {
        if ((error as { name?: string })?.name !== "AbortError") setFailed(true);
      });
    browserApiFetch<{ items: FinanceLine[]; has_more: boolean }>(
      `/api/finance/projects/${project.id}/lines?limit=${LINE_PAGE}${bookId ? `&book=${encodeURIComponent(bookId)}` : ""}`, { signal: controller.signal },
    )
      .then((page) => {
        setLines(page?.items ?? []);
        setHasMore(Boolean(page?.has_more));
      })
      .catch(() => setLines([]));
    return () => controller.abort();
  }, [access.accounting, project.id, bookId, round]);

  async function loadMore() {
    const page = await browserApiFetch<{ items: FinanceLine[]; has_more: boolean }>(
      `/api/finance/projects/${project.id}/lines?limit=${LINE_PAGE}&offset=${lines.length}${bookId ? `&book=${encodeURIComponent(bookId)}` : ""}`,
    ).catch(() => null);
    if (!page) return;
    setLines((current) => [...current, ...page.items]);
    setHasMore(page.has_more);
  }

  const leaves = (data?.accounts ?? []).filter((account) => !account.is_group && (account.budget_rappen != null || account.actual_rappen !== 0));

  return (
    <div className="project-finance">
      {/* Reihenfolge (Mockup 1.19): zuerst Leistungen mit «Verrechnen», danach Budget und Buchungen */}
      {access.billingRead ? (
        <section aria-labelledby="project-finance-billing" className="project-finance-billing">
          <h2 className="project-section-title" id="project-finance-billing">{t("finance.billingTitle")}</h2>
          <ProjectBillingView
            embedded
            books={books}
            currency={currency}
            canManage={access.billingManage}
            initialProject={{ id: project.id, number: project.number, title: project.title, status: project.status }}
          />
        </section>
      ) : null}
      {access.accounting ? (
        <section aria-labelledby="project-finance-budget">
          <div className="project-links-head">
            <h2 className="project-section-title" id="project-finance-budget">{t("finance.budgetTitle")}</h2>
            {books.length > 1 ? (
              <Select value={bookId} onChange={(event) => setBookId(event.target.value)} aria-label={t("finance.book")}>
                <option value="">{t("finance.defaultBook")}</option>
                {books.map((book) => <option key={book.id} value={book.id}>{book.name}</option>)}
              </Select>
            ) : null}
          </div>
          {!data ? (
            <LoadState failed={failed} onRetry={() => setRound((value) => value + 1)} />
          ) : (
            <>
              {data.fiscal_year_label ? <p className="muted">{t("finance.year", { year: data.fiscal_year_label })}{data.fiscal_year_closed ? ` · ${t("finance.yearClosed")}` : ""}</p> : null}
              <div className="project-tiles">
                <StatTile label={t("finance.tileIncome")} value={<span className="num">{money(data.income_actual_rappen)}</span>}
                  hint={t("finance.ofBudget", { budget: money(data.income_budget_rappen) })} />
                <StatTile label={t("finance.tileExpense")} value={<span className="num">{money(data.expense_actual_rappen)}</span>}
                  hint={t("finance.ofBudget", { budget: money(data.expense_budget_rappen) })} />
                <StatTile label={t("finance.tileResult")} value={<span className="num">{money(data.result_actual_rappen)}</span>}
                  hint={t("finance.ofBudget", { budget: money(data.result_budget_rappen) })} />
                {data.direct_budget_rappen != null ? (
                  <StatTile label={t("finance.tileCostTarget")} value={<span className="num">{money(data.direct_expense_actual_rappen)}</span>}
                    hint={t("finance.costTargetHint", { target: money(data.direct_budget_rappen), rest: money(data.direct_remaining_rappen) })} />
                ) : null}
              </div>
              {data.conflicting_line_count > 0 ? <StatusBanner tone="warning" message={t("finance.conflicting", { count: data.conflicting_line_count })} /> : null}
              {data.unassigned_line_count > 0 ? <StatusBanner tone="info" message={t("finance.unassigned", { count: data.unassigned_line_count })} /> : null}
              {data.line_count === 0 && data.event_budgets.length === 0 && data.direct_budget_rappen == null ? (
                <p className="muted">{t("finance.empty")}</p>
              ) : null}

              {data.event_budgets.length || data.hidden_event_budget_count ? (
                <details className="project-details">
                  <summary>{t("finance.eventBudgets", { count: data.event_budgets.length + data.hidden_event_budget_count })}</summary>
                  <DataTable columns={[
                    { key: "event", label: t("finance.colEvent") },
                    { key: "income", label: t("finance.colIncomeBudget"), numeric: true },
                    { key: "expense", label: t("finance.colExpenseBudget"), numeric: true },
                  ]}>
                    {data.event_budgets.map((row) => (
                      <tr key={row.event_id}>
                        <td>
                          <Link href={"/finances/project-budget" as Route}>{row.event_title ?? t("finance.hiddenEvent")}</Link>
                          {row.event_date ? <span className="muted num"> · {formatDate(row.event_date)}</span> : null}
                        </td>
                        <td className="num num-end">{money(row.income_budget_rappen)}</td>
                        <td className="num num-end">{money(row.expense_budget_rappen)}</td>
                      </tr>
                    ))}
                  </DataTable>
                  {data.hidden_event_budget_count ? <p className="field-help">{t("finance.hiddenBudgets", { count: data.hidden_event_budget_count })}</p> : null}
                </details>
              ) : null}

              {leaves.length ? (
                <DataTable columns={[
                  { key: "account", label: t("finance.colAccount") },
                  { key: "budget", label: t("finance.colBudget"), numeric: true },
                  { key: "actual", label: t("finance.colActual"), numeric: true },
                ]}>
                  {leaves.map((account) => (
                    <tr key={account.account_id}>
                      <td>{[account.number, account.name].filter(Boolean).join(" ")}</td>
                      <td className="num num-end">{money(account.budget_rappen)}</td>
                      <td className="num num-end">{money(account.actual_rappen)}</td>
                    </tr>
                  ))}
                </DataTable>
              ) : null}

              {lines.length ? (
                <section aria-labelledby="project-finance-lines">
                  <h3 className="project-section-title" id="project-finance-lines">{t("finance.linesTitle", { count: data.line_count })}</h3>
                  <DataTable columns={[
                    { key: "date", label: t("finance.colDate") },
                    { key: "text", label: t("finance.colText") },
                    { key: "account", label: t("finance.colAccount") },
                    { key: "amount", label: t("finance.colAmount"), numeric: true },
                  ]}>
                    {lines.map((line, index) => (
                      <tr key={`${line.entry_id}-${index}`}>
                        <td className="num">{formatDate(line.entry_date)}</td>
                        <td>{line.description}{line.event_title ? <span className="muted"> · {line.event_title}</span> : null}</td>
                        <td>{[line.account_number, line.account_name].filter(Boolean).join(" ")}</td>
                        <td className="num num-end">{money(line.signed_rappen)}</td>
                      </tr>
                    ))}
                  </DataTable>
                  {hasMore ? <button type="button" className="button-secondary" onClick={() => void loadMore()}>{t("finance.moreLines")}</button> : null}
                </section>
              ) : null}
            </>
          )}
        </section>
      ) : null}

      <p className="field-help">{t("finance.noCostRates")}</p>
    </div>
  );
}
