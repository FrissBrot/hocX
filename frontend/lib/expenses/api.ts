import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import type { Expense, ExpenseSummary, ExpenseWrite } from "@/lib/expenses/types";

const base = "/api/expenses";
const id_ = (id: string) => encodeURIComponent(id);

export const fetchMyExpenses = () => browserApiFetch<{ items: ExpenseSummary[] }>(`${base}/mine`);
export const fetchExpense = (id: string) => browserApiFetch<Expense>(`${base}/${id_(id)}`);
export const createExpense = (body: ExpenseWrite) => browserApiFetch<Expense>(base, { method: "POST", body: JSON.stringify(body) });
export const updateExpense = (id: string, body: ExpenseWrite) => browserApiFetch<Expense>(`${base}/${id_(id)}`, { method: "PUT", body: JSON.stringify(body) });
export const deleteExpense = (id: string) => browserApiFetch<void>(`${base}/${id_(id)}`, { method: "DELETE" });
export const submitExpense = (id: string, lockVersion: number) =>
  browserApiFetch<Expense>(`${base}/${id_(id)}/submit`, { method: "POST", body: JSON.stringify({ lock_version: lockVersion }) });
export const deleteExpenseFile = (id: string, fileId: string) => browserApiFetch<void>(`${base}/${id_(id)}/files/${id_(fileId)}`, { method: "DELETE" });
export const setExpenseAccounts = (id: string, lines: { line_id: string; expense_account_id: string }[], bookId?: string) =>
  browserApiFetch<Expense>(`${base}/${id_(id)}/accounts`, { method: "PUT", body: JSON.stringify({ lines, book_id: bookId ?? null }) });
export const payExpense = (id: string, body: { finance_account_id: string; paid_on: string }) =>
  browserApiFetch<Expense>(`${base}/${id_(id)}/pay`, { method: "POST", body: JSON.stringify(body) });
export const orderExpense = (id: string, orderId: string) =>
  browserApiFetch<Expense>(`${base}/${id_(id)}/payment-order`, { method: "POST", body: JSON.stringify({ order_id: orderId }) });

export function uploadExpenseFiles(id: string, lineId: string | null, files: File[]) {
  const body = new FormData();
  for (const file of files) body.append("files", file);
  if (lineId) body.append("line_id", lineId);
  return browserApiFetch<{ created: unknown[]; rejected: { name: string; code?: string }[] }>(`${base}/${id_(id)}/files`, {
    method: "POST", body, timeoutMs: LONG_RUNNING_TIMEOUT_MS,
  });
}

export function expenseFileUrl(apiBase: string, id: string, fileId: string): string {
  return `${apiBase}${base}/${id_(id)}/files/${id_(fileId)}/content`;
}
