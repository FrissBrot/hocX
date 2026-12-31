import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api/client";
import { formatMoney } from "@/lib/utils/format";

import { financeErrorMessage, isStaleVersion, lockedReasonText } from "./finance-errors";

const t = (key: string, values?: Record<string, string | number>) => (values ? `${key}:${JSON.stringify(values)}` : key);

describe("financeErrorMessage", () => {
  it("Kassenbuch: Zahlung mit Vorsteuer in abgerechneter MWST-Periode nennt Sperre und ersten offenen Tag (Entscheid 30.12.)", () => {
    const route = new ApiError("x", "invalid", 422, { code: "cashbook_vat_period_settled", message: "x", params: { date: "2026-12-31", next: "2027-01-01" } });
    expect(financeErrorMessage(route, t, "saveFailed")).toBe('errors.cashbook_vat_period_settled:{"date":"31.12.2026","next":"01.01.2027"}');
    const bank = new ApiError("x", "conflict", 409, { code: "supplier_cashbook_vat_period_settled", message: "x", params: { date: "2026-12-31", next: "2027-01-01" } });
    expect(financeErrorMessage(bank, t, "saveFailed")).toContain("errors.cashbook_vat_period_settled:");
    expect(financeErrorMessage(new ApiError("x", "invalid", 422, { code: "cashbook_vat_period_settled" }), t, "saveFailed"))
      .toBe("errors.cashbook_vat_period_settled_generic");
  });

  it("erkennt eine inzwischen geänderte Buchung (E12) und übersetzt sie", () => {
    const stale = new ApiError("x", "conflict", 409, { code: "stale_version", message: "x" });
    expect(isStaleVersion(stale)).toBe(true);
    expect(financeErrorMessage(stale, t, "saveTxFailed")).toBe("errors.stale_version");
    expect(isStaleVersion(new ApiError("x", "conflict", 409, { code: "fine_transaction" }))).toBe(false);
  });

  it("übersetzt 409 anhand des Codes statt den Backend-Text zu zeigen", () => {
    const error = new ApiError("Diese Buchung gehört …", "conflict", 409, { code: "todo_fine_transaction", message: "x" });
    expect(financeErrorMessage(error, t, "saveTxFailed")).toBe("errors.todo_fine_transaction");
    expect(financeErrorMessage(new ApiError("x", "conflict", 409, { code: "unbekannt" }), t, "saveTxFailed")).toBe("errors.conflict");
  });

  it("übersetzt Codes der Projekt-Verrechnung (1.19 P8) mit Anzahl, unbekannte allgemein", () => {
    const taken = new ApiError("x", "conflict", 409, { code: "billing_selection_taken", message: "x", params: { count: 3 } });
    expect(financeErrorMessage(taken, t, "projectBilling.actionFailed")).toBe('errors.billing.selection_taken:{"count":3,"max":0}');
    expect(financeErrorMessage(new ApiError("x", "conflict", 409, { code: "billing_preview_stale" }), t, "x")).toBe('errors.billing.preview_stale:{"count":0,"max":0}');
    expect(financeErrorMessage(new ApiError("x", "conflict", 409, { code: "billing_neu" }), t, "x")).toBe("errors.billing.generic");
    expect(financeErrorMessage(new ApiError("x", "invalid", 422, { code: "billing_line_missing" }), t, "x")).toBe("errors.billing_line_missing");
  });

  it("erkennt den Nur-Lesen-Zustand und sonstige Fehler", () => {
    // Zentrale 403 mit Code (backend core/security.py), der Text ist schon übersetzt
    expect(financeErrorMessage(new ApiError("übersetzt", "auth", 403, { code: "feature_read_only", message: "Feature 'finance' nur noch lesend (nicht mehr im Abo)" }), t, "saveTxFailed")).toBe("errors.readOnly");
    expect(financeErrorMessage(new ApiError("übersetzt", "auth", 403, { code: "permission_required", message: "Permission required" }), t, "saveTxFailed")).toBe("errors.forbidden");
    expect(financeErrorMessage(new ApiError("Transaction could not be created", "backend", 400), t, "saveTxFailed")).toBe("saveTxFailed");
  });
});

describe("lockedReasonText", () => {
  it("erklärt gesperrte Buchungen", () => {
    expect(lockedReasonText({ locked_reason: null }, t)).toBeNull();
    expect(lockedReasonText({ locked_reason: "todo_fine_transaction", locked_detail: "Max" }, t)).toBe('locked.todoFine:{"name":"Max"}');
    expect(lockedReasonText({ locked_reason: "protocol_finalized", locked_detail: "12" }, t)).toBe('locked.protocolNumber:{"number":"12"}');
    expect(lockedReasonText({ locked_reason: "protocol_finalized", locked_detail: null }, t)).toBe("locked.protocol");
    // Paket 5: Bein einer buchübergreifenden Umbuchung
    expect(lockedReasonText({ locked_reason: "transfer_leg", locked_detail: "grp" }, t)).toBe("locked.transfer");
  });

  it("nennt ohne Bussen-System (1.15) keine Busse, die Buchung bleibt gesperrt", () => {
    expect(lockedReasonText({ locked_reason: "fine_transaction", locked_detail: "Max" }, t, false)).toBe("locked.label");
    expect(lockedReasonText({ locked_reason: "todo_fine_transaction", locked_detail: "Max" }, t, false)).toBe("locked.label");
    expect(lockedReasonText({ locked_reason: "fiscal_year_closed", locked_detail: "2025" }, t, false)).toBe('locked.fiscalYear:{"year":"2025"}');
  });
});

describe("formatMoney", () => {
  it("formatiert mit Schweizer Tausendertrennung und Währung", () => {
    expect(formatMoney(1234.5, "CHF", "de")).toMatch(/^1['’]234\.50 CHF$/); // Trennzeichen je nach ICU-Version
    expect(formatMoney(-3, "EUR", "de", { currencyFirst: true })).toBe("EUR −3.00");
    expect(formatMoney(2, "", "de", { sign: true })).toBe("+2.00");
  });
});
