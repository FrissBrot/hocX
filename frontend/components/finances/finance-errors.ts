import { formatDate } from "@/lib/utils/format";
import type { FinanceTransaction } from "@/types/api";

type TFunc = (key: string, values?: Record<string, string | number>) => string;

const CONFLICT_CODES = new Set([
  "fine_transaction", "todo_fine_transaction", "protocol_finalized", "account_not_empty",
  // 1.13: Geschäftsjahr, Storno, Kategorien, Geschäftsjahre
  "fiscal_year_closed", "already_reversed", "reversal_not_reversible", "reversed", "reversal",
  "category_in_use", "system_category", "already_closed", "not_ended", "previous_open", "not_closed", "later_closed",
  // 1.13 Nachträge: vorzeitiger Abschluss, angenommene Jahre, Fremdwährung, Bussen zurückerstatten
  "not_started", "range_not_editable", "range_invalid", "range_closed", "bookings_outside", "currency_locked",
  "already_refunded", "not_collected", "no_transaction",
  // 1.15 (E12): Buchung wurde seit dem Laden von jemand anderem geändert
  "stale_version",
  // 1.16: Beleg an abgeschlossener/stornierter Buchung löschen
  "transaction_frozen",
  // 1.18 F2: einfache Buchung einer Journalbuchung - wird nur über das Journal geändert/storniert
  "journal_entry",
  // 1.19 MW: Steuerkonto der MWST, widersprüchliche MWST-Angaben (Datenbank-Prüfung)
  "vat_account_in_use", "vat_inconsistent",
  // 1.19 C2: automatische Umbuchung des Kontoauszug-Abgleichs - nur dort rückgängig
  "bank_line_transfer",
  // 1.19 GP6: Buchung einer Zahlung an eine Lieferantenrechnung
  "supplier_invoice_payment",
  // 1.19 (Altfehler): Buchung einer Kundenzahlung an eine Rechnung
  "invoice_payment",
  // 1.19 Ü: Buchung eines Guthabens (Vorauszahlungen)
  "credit_balance",
  // 1.19 (2230): MWST-Periode schon abgerechnet (Datenbank-Prüfung)
  "vat_period_settled",
  // 1.19 (Finanz-Review K6): Kategorie ist Ertragskonto einer Tätigkeit (Einstellungen › Zeit)
  "activity_account_in_use",
]);
/** Ungültige Eingaben mit Code (422): Kategorie unbekannt/archiviert, Begründung fehlt. */
const INVALID_CODES = new Set([
  "category_not_found", "category_archived", "reason_required", "name_required",
  // 1.19 MW: MWST-Einstellungen und Sätze der Positionen
  "vat_number_invalid", "vat_number_required", "vat_rates_required", "vat_account_invalid", "vat_rate_not_found",
  "vat_rate_not_valid", "vat_not_enabled", "vat_rate_duplicate", "vat_rate_invalid", "vat_rate_label_invalid", "vat_rate_code_invalid",
  // 1.19 MW2: Zeitraum der MWST-Auswertung
  "vat_report_range",
  // 1.19 (Altfehler): Zahlbetrag 0.00 bzw. negativ - klare Meldung statt «ungültig»
  "total_not_positive",
  // 1.19 (2230): «MWST abgerechnet bis» - Beleg in abgerechneter Periode, Einstellung ungültig
  "vat_period_settled", "vat_settled_future", "vat_settled_requires_vat", "vat_settled_invalid",
  // 1.19 P8: Leistungs-Zeilen aus der Verrechnung (nur über «Entfernen»), Projekt eines Verrechnungs-Entwurfs fest
  "billing_line_missing", "billing_project_fixed",
  // 1.19 (Bug-Bounty): Gutschrift-Datum vor dem Rechnungsdatum bzw. in der Zukunft
  "date_before_issue", "date_in_future",
  // 1.19 Design Nr. 54: «Betrifft Mitglied» nur zu einem zahlenden Geschäftspartner
  "subject_not_payer", "subject_not_found", "subject_without_partner",
]);
/** Verrechnung (1.19 P8): Codes «billing_*» der Projekt-Verrechnung, unabhängig vom HTTP-Status übersetzt. */
const BILLING_CODES = new Set([
  "nothing_selected", "too_many_lines", "selection_invalid", "selection_taken", "selection_not_billable",
  "project_without_partner", "project_not_billable", "project_ended", "preview_stale", "charge_billed", "charge_kind",
  "charge_unit", "charge_description", "charge_amount", "charge_date", "last_line", "line_not_found", "amount_invalid",
  "book_not_found", "version_conflict", "locked", "immutable", "inconsistent", "no_timesheet", "vat_not_enabled",
  "vat_rate_not_found", "partner_inactive", "partner_not_found", "vat_rate_change_in_selection", "too_many_items",
  "charge_has_history",
]);

/** Codes der Bussen-Aktionen (FineDeleteError, TodoFineError), unabhängig vom HTTP-Status übersetzt. */
const FINE_CODES = new Set(["no_account", "protocol_closed", "no_open_protocol", "reason_required", "foreign_currency_account"]);

function detailCodeOf(detail: unknown): string {
  return detail && typeof detail === "object" && "code" in detail ? String((detail as { code: unknown }).code) : "";
}

/**
 * Backend-Fehler im Finanzbereich als übersetzte Meldung statt rohem (deutschem/englischem) Backend-Text:
 * Bussen-Codes (FINE_CODES), 409 mit Code (finance_repository.FinanceConflictError), 403 im Nur-Lesen-Zustand bzw. ohne
 * Recht, 422 bei ungültiger Eingabe, sonst der Bereichs-Fallback. `t` ist useTranslations("finances").
 */
/**
 * Kassenbuch (Produktentscheid 30.12.2026): Ausgabe mit Vorsteuer in einer abgerechneten MWST-Periode. Der Hinweis nennt
 * das Sperrdatum und den ersten offenen Tag und sagt, was zu tun ist (Datum in offener Periode oder Korrektur in der
 * nächsten Abrechnung). Gilt für «Zahlung erfassen» und den Kontoauszug (Code mit Präfix «supplier_»).
 */
export function cashbookVatSettledMessage(error: unknown, t: TFunc): string | null {
  const { detail } = (error ?? {}) as { detail?: unknown };
  const code = detailCodeOf(detail);
  if (code !== "cashbook_vat_period_settled" && code !== "supplier_cashbook_vat_period_settled") return null;
  const params = (detail as { params?: { date?: string; next?: string } }).params ?? {};
  return params.date && params.next
    ? t("errors.cashbook_vat_period_settled", { date: formatDate(params.date), next: formatDate(params.next) })
    : t("errors.cashbook_vat_period_settled_generic");
}

export function financeErrorMessage(error: unknown, t: TFunc, fallbackKey: string): string {
  // Duck-Typing statt instanceof ApiError: so greift es auch für Fehlerobjekte aus Tests/Mocks
  const { status, detail } = (error ?? {}) as { status?: number; detail?: unknown };
  const code = detailCodeOf(detail);
  const cashbookVat = cashbookVatSettledMessage(error, t);
  if (cashbookVat) return cashbookVat;
  if (FINE_CODES.has(code)) return t(`errors.${code}`);
  if (code.startsWith("billing_") && !INVALID_CODES.has(code)) {
    const billing = code.slice("billing_".length);
    const params = detail && typeof detail === "object" && "params" in detail ? ((detail as { params?: Record<string, string | number> }).params ?? {}) : {};
    return BILLING_CODES.has(billing) ? t(`errors.billing.${billing}`, { count: 0, max: 0, ...params }) : t("errors.billing.generic");
  }
  if (status === 409) {
    return CONFLICT_CODES.has(code) ? t(`errors.${code}`) : t("errors.conflict");
  }
  if (status === 403) {
    return code === "feature_read_only" ? t("errors.readOnly") : t("errors.forbidden");
  }
  if (status === 422) return INVALID_CODES.has(code) ? t(`errors.${code}`) : t("errors.invalid");
  return t(fallbackKey);
}

/** Code und Parameter eines Verrechnungs-Fehlers («billing_<code>», 1.19 P8) ohne Präfix, sonst `null`. */
export function billingErrorOf(error: unknown): { code: string; params: Record<string, unknown> } | null {
  const { detail } = (error ?? {}) as { detail?: unknown };
  const code = detailCodeOf(detail);
  if (!code.startsWith("billing_")) return null;
  const params = detail && typeof detail === "object" && "params" in detail ? ((detail as { params?: Record<string, unknown> }).params ?? {}) : {};
  return { code: code.slice("billing_".length), params };
}

/** 409 «stale_version» (E12): die Buchung hat sich seit dem Laden geändert - neu laden statt überschreiben. */
export function isStaleVersion(error: unknown): boolean {
  const { status, detail } = (error ?? {}) as { status?: number; detail?: unknown };
  return status === 409 && detailCodeOf(detail) === "stale_version";
}

/** Buchung stammt aus einer einkassierten Busse (Anwesenheit oder Pendenz). */
export function isFineTransaction(tx: Pick<FinanceTransaction, "locked_reason">): boolean {
  return tx.locked_reason === "fine_transaction" || tx.locked_reason === "todo_fine_transaction";
}

/** Erklärung, warum eine Buchung gesperrt ist (Tooltip/Hinweis am Schloss). `finesVisible` = false
 * (Bussen-System aus, 1.15): Buchungen aus Bussen bleiben gesperrt, aber ohne Bussen-Kontext
 * (kein Name, kein Verweis auf «Bussen → Wiedereröffnen»), nur «Gesperrte Buchung». */
export function lockedReasonText(tx: Pick<FinanceTransaction, "locked_reason" | "locked_detail">, t: TFunc, finesVisible = true): string | null {
  if (!tx.locked_reason) return null;
  if (!finesVisible && isFineTransaction(tx)) return t("locked.label");
  const detail = tx.locked_detail ?? "";
  if (tx.locked_reason === "protocol_finalized") return detail ? t("locked.protocolNumber", { number: detail }) : t("locked.protocol");
  if (tx.locked_reason === "todo_fine_transaction") return t("locked.todoFine", { name: detail });
  if (tx.locked_reason === "fiscal_year_closed") return t("locked.fiscalYear", { year: detail });
  if (tx.locked_reason === "journal_entry") return detail ? t("locked.journalNumber", { number: detail }) : t("locked.journal");
  if (tx.locked_reason === "reversed") return t("locked.reversed");
  if (tx.locked_reason === "reversal") return t("locked.reversal");
  if (tx.locked_reason === "transfer_leg") return t("locked.transfer");
  // 1.19 GP6: Zahlung einer Lieferantenrechnung - nur über die Rechnung bzw. den Bankabgleich rückgängig
  if (tx.locked_reason === "supplier_invoice_payment") return t("locked.supplierPayment");
  // 1.19 (Altfehler): Zahlung einer Kundenrechnung - nur über den Bankabgleich bzw. die Rechnung rückgängig
  if (tx.locked_reason === "invoice_payment") return detail ? t("locked.invoicePayment", { number: detail }) : t("locked.invoicePaymentPlain");
  // 1.19 Ü: Eingangs-/Auflösungsbuchung eines Guthabens - nur über den Reiter «Guthaben» bzw. den Bankabgleich
  if (tx.locked_reason === "credit_balance") return t("locked.creditBalance");
  return t("locked.fine", { name: detail });
}

/** 409 «confirm_not_executed» (1.19 GP6/Ü3): heruntergeladener Zahlungsauftrag mit Lieferanten- oder Rückzahlungszeilen -
 * Löschen nur nach der Bestätigung, dass die Datei nicht bei der Bank ausgeführt wurde (sonst Doppelzahlung). */
export function needsNotExecutedConfirm(error: unknown): boolean {
  const { status, detail } = (error ?? {}) as { status?: number; detail?: unknown };
  return status === 409 && detailCodeOf(detail) === "confirm_not_executed";
}
