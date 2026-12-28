// Auslagen (1.20 K13): Formen wie backend/app/schemas/expense.py.

export type ExpenseStatus = "draft" | "submitted" | "changes_requested" | "approved" | "rejected" | "withdrawn";

export type ExpenseLine = { id: string; position: number; spent_on: string; description: string; amount_rappen: number; expense_account_id: string | null };
export type ExpenseFile = { id: string; line_id: string | null; name: string; mime_type: string | null; scan_status: string; size_bytes: number | null };

export type Expense = {
  id: string;
  status: ExpenseStatus;
  title: string;
  book_id: string;
  book_name: string;
  project_id: string | null;
  project_title: string | null;
  payee_name: string | null;
  payee_iban: string | null;
  payee_iban_masked: boolean;
  currency: string;
  total_rappen: number;
  requester_name: string | null;
  is_mine: boolean;
  approval_id: string | null;
  approval_revision: number | null;
  approval_status: string | null;
  reason: string | null;
  submitted_at: string | null;
  decided_at: string | null;
  paid: boolean;
  open_rappen: number | null;
  in_payment_order: boolean;
  supplier_invoice_number: string | null;
  lock_version: number;
  can_edit: boolean;
  can_submit: boolean;
  can_set_accounts: boolean;
  can_pay: boolean;
  lines: ExpenseLine[];
  files: ExpenseFile[];
};

export type ExpenseSummary = { id: string; status: ExpenseStatus; title: string; total_rappen: number; currency: string; paid: boolean; updated_at: string };

export type ExpenseLineWrite = { id?: string | null; spent_on: string; description: string; amount_rappen: number };
export type ExpenseWrite = { title: string; project_id?: string | null; payee_name?: string | null; payee_iban?: string | null; lines: ExpenseLineWrite[]; lock_version?: number | null };
