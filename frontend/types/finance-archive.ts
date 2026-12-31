// Finanz-Archiv (1.19 B0): Typen der Routen /api/finance/archive* und /api/statistics/finance-years.
// Beträge immer als Rappen-Ganzzahl.

export type ArchiveWarning =
  | "date_missing" | "date_invalid" | "date_outside_year"
  | "amount_missing" | "amount_invalid" | "amount_too_large" | "amount_implausible" | "amount_both" | "amount_zero"
  | "income_negative" | "expense_sign" | "date_future" | "category_missing" | "balance_invalid" | "balance_mismatch" | "sum_row" | "carry_forward" | "year_missing" | "year_from_weekday";

export type ArchiveAccount = { id: string; number: string | null; name: string | null; template_key: string | null; kind: string };

export type ArchiveCategory = {
  category: string;
  rows: number;
  income_rappen: number;
  expense_rappen: number;
  suggested_account_id: string | null;
};

export type ArchiveYearPreview = {
  label: string;
  start: string;
  end: string;
  rows: number;
  warning_count: number;
  income_rappen: number;
  expense_rappen: number;
  existing_imported_at: string | null;
  existing_rows: number | null;
  has_live_bookings: boolean;
};

export type ArchiveRow = {
  row_number: number;
  entry_date: string | null;
  date_raw: string;
  text: string;
  category: string;
  amount_rappen: number | null;
  amount_raw: string;
  balance_rappen: number | null;
  balance_raw: string;
  receipt: string;
  kind: "entry" | "sum" | "carry";
  warnings: ArchiveWarning[];
  year_start?: string | null;
};

export type ArchivePreview = {
  detected_columns: string[];
  resolved_map: Record<string, string>;
  samples: Record<string, string>;
  date_format: string;
  decimal: string;
  source_format: "csv" | "xlsx";
  row_count: number;
  warning_count: number;
  rows: ArchiveRow[];
  years: ArchiveYearPreview[];
  categories: ArchiveCategory[];
  accounts: ArchiveAccount[];
  /** Zeilen mit Datum ohne Jahr, deren Wochentag kein nahes Jahr eindeutig ergibt (Geschäftsjahr wählen). */
  undated_rows: number;
  undated_options: { label: string; start: string; end: string }[];
};

export type ArchiveImportResult = {
  batches: { id: string; year_label: string; rows: number; warning_count: number; replaced: boolean }[];
};

export type ArchiveBatch = {
  id: string;
  book_id: string;
  book_name: string;
  year_label: string;
  year_start: string;
  year_end: string;
  source_filename: string;
  source_format: "csv" | "xlsx";
  imported_at: string;
  imported_by_name: string | null;
  rows: number;
  warning_count: number;
  income_rappen: number;
  expense_rappen: number;
  currency: string;
};

export type ArchiveAccountRef = { account_number?: string | null; account_name?: string | null; account_template_key?: string | null };

export type ArchiveEntry = ArchiveRow & ArchiveAccountRef & { account_id: string | null };

export type ArchiveCategoryTotal = ArchiveAccountRef & { category: string; rows: number; income_rappen: number; expense_rappen: number };

export type ArchiveBatchDetail = { batch: ArchiveBatch; entries: ArchiveEntry[]; categories: ArchiveCategoryTotal[] };

export type FinanceYearPoint = {
  label: string;
  start: string;
  end: string;
  income_rappen: number;
  expense_rappen: number;
  source: "ledger" | "archive";
};

export type FinanceYears = { currency: string; book_id: string | null; has_archive: boolean; years: FinanceYearPoint[] };
