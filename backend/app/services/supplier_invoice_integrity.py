"""Tageslauf Lieferantenrechnungen (1.19 GP6): Invarianten der Kreditoren je Mandant prüfen, **nie korrigieren**
(Qualitätsregel Finanzen 8). Ein Fund lässt den Lauf fehlschlagen (/admin/jobs, «Braucht Aufmerksamkeit»).

Je erfasste Rechnung, direkt auf den Rohdaten:

1. Aufstellung neu gerechnet (``supplier_invoice_math.breakdown`` aus Brutto und eingefrorenem Satz je Zeile) = gespeicherte
   Netto/Vorsteuer je Zeile und Kopf;
2. bezahlt = Summe der Zahlungen, Status = ``status_for`` (bzw. storniert ohne Zahlung);
3. Erfassungs-Buchung (doppisch): Kreditoren Haben = Brutto, Vorsteuer Soll = Steuer ohne Kostenstelle, Aufwand Soll = Netto;
   Storno = genaues Spiegelbild;
4. Zahlungen: jede Buchung der Zahlung gehört zum Geldkonto der Zahlung; Summe der Buchungen = −Betrag; doppisch auf das
   Kreditorenkonto, im Kassenbuch Aufteilung = Buchungen und Summe aller Aufteilungen = Sollwert des bezahlten Betrags.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import FinanceTransaction, LedgerAccount, LedgerLine
from app.models.supplier_invoice_entities import SupplierInvoice, SupplierInvoiceLine, SupplierInvoicePayment
from app.services import invoice_math
from app.services import supplier_invoice_ledger as ledger
from app.services import supplier_invoice_math as math


class PayablesIntegrityError(RuntimeError):
    """Eine Kreditoren-Invariante ist verletzt (darf nie vorkommen); korrigiert wird nichts."""


def _rappen(amount) -> int:
    return int((Decimal(amount) * 100).to_integral_value())


def _entry_sums(db: Session, entry_id: int, tenant_id: int) -> dict:
    rows = db.execute(
        select(LedgerLine.debit_rappen, LedgerLine.credit_rappen, LedgerLine.event_id, LedgerLine.project_id,
               LedgerAccount.template_key)
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(LedgerLine.entry_id == entry_id, LedgerLine.tenant_id == tenant_id)
    ).all()
    out = {"payables": 0, "vat": 0, "other": 0, "vat_cost_center": False}
    for r in rows:
        net = int(r.debit_rappen) - int(r.credit_rappen)
        if r.template_key == "payables":
            out["payables"] += net
        elif r.template_key == "vat_input":
            out["vat"] += net
            out["vat_cost_center"] |= r.event_id is not None or r.project_id is not None
        else:
            out["other"] += net
    return out


def _entry_by_account(db: Session, entry_id: int, tenant_id: int) -> dict[int, int]:
    """Saldo (Soll − Haben) je Konto einer Buchung ohne Kreditoren und Vorsteuer."""
    rows = db.execute(
        select(LedgerLine.ledger_account_id, LedgerLine.debit_rappen, LedgerLine.credit_rappen, LedgerAccount.template_key)
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(LedgerLine.entry_id == entry_id, LedgerLine.tenant_id == tenant_id)
    ).all()
    out: dict[int, int] = {}
    for r in rows:
        if r.template_key in ("payables", "vat_input"):
            continue
        out[r.ledger_account_id] = out.get(r.ledger_account_id, 0) + int(r.debit_rappen) - int(r.credit_rappen)
    return {k: v for k, v in out.items() if v}


def _rate_groups(lines: list[SupplierInvoiceLine]) -> list[dict]:
    groups: dict[int | None, dict] = {}
    for line in lines:
        g = groups.setdefault(line.vat_rate_bp, {"rate_bp": line.vat_rate_bp, "net_rappen": 0, "vat_rappen": 0})
        g["net_rappen"] += int(line.net_rappen)
        g["vat_rappen"] += int(line.vat_rappen)
    return [groups[r] for r in sorted(groups, key=lambda r: (r is None, -(r or 0)))]


def invoice_consistent(db: Session, invoice: SupplierInvoice) -> bool:
    lines = list(db.scalars(select(SupplierInvoiceLine).where(SupplierInvoiceLine.invoice_id == invoice.id)
                            .order_by(SupplierInvoiceLine.position)))
    if not lines:
        return False
    declared = {int(d["rate_bp"]): int(d["vat_rappen"]) for d in (invoice.vat_declared or []) if d.get("rate_bp") is not None}
    result = math.breakdown([(int(line.amount_rappen), line.vat_rate_bp) for line in lines], declared)
    if (result["total_rappen"] != invoice.total_rappen or result["vat_rappen"] != invoice.vat_rappen
            or result["net_rappen"] != invoice.net_rappen):
        return False
    if any(line.net_rappen != part["net_rappen"] or line.vat_rappen != part["vat_rappen"]
           for line, part in zip(lines, result["lines"])):
        return False
    payments = list(db.scalars(select(SupplierInvoicePayment).where(SupplierInvoicePayment.invoice_id == invoice.id)
                               .order_by(SupplierInvoicePayment.id)))
    paid = sum(int(p.amount_rappen) for p in payments)
    if paid != invoice.paid_rappen:
        return False
    if invoice.status == "cancelled":
        if paid != 0:
            return False
    elif invoice.status != math.status_for(int(invoice.total_rappen), paid):
        return False
    total, vat, net = int(invoice.total_rappen), int(invoice.vat_rappen), int(invoice.net_rappen)
    if invoice.ledger_entry_id is not None:
        sums = _entry_sums(db, invoice.ledger_entry_id, invoice.tenant_id)
        if sums != {"payables": -total, "vat": vat, "other": net, "vat_cost_center": False}:
            return False
        if invoice.cancel_entry_id is not None:
            back = _entry_sums(db, invoice.cancel_entry_id, invoice.tenant_id)
            if back != {"payables": total, "vat": -vat, "other": -net, "vat_cost_center": False}:
                return False
    elif invoice.cancel_entry_id is not None and invoice.opening_entry_id is None:
        return False
    payables_id = db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == invoice.book_id,
                                                           LedgerAccount.template_key == "payables"))
    expense_by_position = {line.position: line.expense_account_id for line in lines}
    positions = [line.position for line in lines]
    groups = _rate_groups(lines)
    by_id = {p.id: p for p in payments}
    nets = [int(line.net_rappen) for line in lines]
    red_parts, red_vat, red_by_rate = [0] * len(lines), 0, {}
    booked_parts, booked_vat = [0] * len(lines), 0
    money = reduced = 0
    for payment in payments:
        is_money = payment.kind == "payment"
        amount = int(payment.amount_rappen)
        # Rückbuchung: gleiche Art und Spiegelbild des Originals (Geld wie Minderung)
        if payment.reversed_payment_id is not None:
            original = by_id.get(payment.reversed_payment_id)
            if original is None or original.kind != payment.kind or int(original.amount_rappen) != -amount:
                return False
        red_lines: dict[int, int] = {}
        if not is_money:
            # Minderungsanteil wegunabhängig neu gerechnet: Sollwert(alle geltenden Minderungen) − bisher gespeichert
            t_parts, t_vat = math.settlement_target(reduced + amount, nets, vat)
            rate_target, _rnd = invoice_math.split_credit_by_rate(reduced + amount, groups, 0, credited_before_rappen=0)
            parts_now = [t - h for t, h in zip(t_parts, red_parts)]
            expected_split = {"lines": [{"position": pos, "rappen": r} for pos, r in zip(positions, parts_now) if r],
                              "vat_rappen": t_vat - red_vat}
            expected_vb = [{"rate_bp": g["rate_bp"],
                            "net_rappen": sum(r for line, r in zip(lines, parts_now) if line.vat_rate_bp == g["rate_bp"]),
                            "vat_rappen": int(g["vat_rappen"]) - red_by_rate.get(g["rate_bp"], 0)} for g in rate_target]
            if payment.reversed_payment_id is None:
                # Skonto höchstens 20 %, Abschreibung immer genau der damalige Rest
                if payment.kind == "discount" and amount > math.discount_rappen(total, math.MAX_DISCOUNT_BP):
                    return False
                if payment.kind == "write_off" and amount != total - money - reduced:
                    return False
            if payment.reduction_split != expected_split or payment.vat_breakdown != expected_vb:
                return False
            red_lines = {int(i["position"]): int(i["rappen"]) for i in expected_split.get("lines") or []}
            red_parts = [a + red_lines.get(pos, 0) for a, pos in zip(red_parts, positions)]
            red_vat += int(expected_split.get("vat_rappen") or 0)
            for g in expected_vb:
                red_by_rate[g["rate_bp"]] = red_by_rate.get(g["rate_bp"], 0) + int(g["vat_rappen"])
            if sum(red_lines.values()) + int(expected_split.get("vat_rappen") or 0) != amount:
                return False
        elif payment.reduction_split is not None or payment.vat_breakdown is not None:
            return False
        reduction_vat = sum(int(g["vat_rappen"]) for g in (payment.vat_breakdown or []))
        txs = list(db.scalars(select(FinanceTransaction).where(FinanceTransaction.id.in_(payment.transaction_ids or [0]))))
        if len(txs) != len(set(payment.transaction_ids or [])):
            return False
        if any(tx.account_id != payment.finance_account_id or tx.book_id != invoice.book_id for tx in txs):
            return False
        tx_sum = sum(_rappen(tx.amount) for tx in txs)
        original = by_id.get(payment.reversed_payment_id) if payment.reversed_payment_id is not None else None
        if (original is not None and original.booked_split is not None and payment.booked_split is None
                and ledger.is_double(invoice)):
            # Rückbuchung einer Kassenbuch-Zeile nach der Eröffnung (2190): Geld genau gespiegelt, Minderung ohne Buchung;
            # die Wiedereröffnung (Buchung der Zeile) prüft der Soll-/Ist-Vergleich unten
            if is_money:
                mirrored = sorted(tx.reversal_of_id or 0 for tx in txs)
                if mirrored != sorted(original.transaction_ids or []) or tx_sum != -amount:
                    return False
                money += amount
            else:
                if txs:
                    return False
                reduced += amount
            if payment.ledger_entry_id is None:
                return False
            continue
        if payment.booked_split is None and ledger.is_double(invoice):
            if payment.booked_split is not None:
                return False
            if is_money:
                if tx_sum != -amount or any(tx.category_id != payables_id for tx in txs) or payment.ledger_entry_id is not None:
                    return False
            else:
                # doppische Minderung: «Kreditoren an Aufwand + Vorsteuer», kein Geld
                if txs or payment.ledger_entry_id is None:
                    return False
                sums = _entry_sums(db, payment.ledger_entry_id, invoice.tenant_id)
                if sums != {"payables": amount, "vat": -reduction_vat, "other": -(amount - reduction_vat), "vat_cost_center": False}:
                    return False
                # je Aufwandkonto genau der Zeilenanteil (nicht nur die Summe)
                expected_acc: dict[int, int] = {}
                for pos, r in red_lines.items():
                    expected_acc[expense_by_position[pos]] = expected_acc.get(expense_by_position[pos], 0) - r
                if _entry_by_account(db, payment.ledger_entry_id, invoice.tenant_id) != {k: v for k, v in expected_acc.items() if v}:
                    return False
            if is_money:
                money += amount
            else:
                reduced += amount
            continue
        if payment.booked_split is None or payment.ledger_entry_id is not None:
            return False
        by_pos = {int(i["position"]): int(i["rappen"]) for i in payment.booked_split.get("lines") or []}
        split_vat = int(payment.booked_split.get("vat_rappen") or 0)
        if sum(by_pos.values()) + split_vat != (amount if is_money else 0) or set(by_pos) - set(positions):
            return False
        # Buchungen der Zeile: Aufwandkonto je Zeile bzw. Vorsteuer, Summe −Aufteilung
        actual_vat = sum(-_rappen(tx.amount) for tx in txs if tx.category_id == invoice.input_vat_account_id)
        actual_exp: dict[int, int] = {}
        for tx in txs:
            if tx.category_id != invoice.input_vat_account_id:
                actual_exp[tx.category_id] = actual_exp.get(tx.category_id, 0) - _rappen(tx.amount)
        expected_exp: dict[int, int] = {}
        for pos, rappen in by_pos.items():
            acc = expense_by_position[pos]
            expected_exp[acc] = expected_exp.get(acc, 0) + rappen
        if actual_vat != split_vat or {k: v for k, v in actual_exp.items() if v} != {k: v for k, v in expected_exp.items() if v}:
            return False
        booked_parts = [b + by_pos.get(p, 0) for b, p in zip(booked_parts, positions)]
        booked_vat += split_vat
        if is_money:
            money += amount
        else:
            reduced += amount
    if money + reduced != paid:
        return False
    if not ledger.is_double(invoice) and payments:
        target = math.effective_cashbook_target(money, reduced, [int(line.net_rappen) for line in lines], vat)
        if (booked_parts, booked_vat) != target:
            return False
    if ledger.is_double(invoice):
        # Kreditoren, Aufwand je Zeile und Vorsteuer = Soll-Stand (wegunabhängig, auch nach Eröffnung/Wiedereröffnung)
        if ledger.current_state(db, invoice) != ledger.target_state(db, invoice):
            return False
    return True


def check_tenant(db: Session, tenant_id: int) -> int:
    """Anzahl Abweichungen der erfassten Lieferantenrechnungen eines Mandanten (Soll 0)."""
    failures = 0
    for invoice in db.scalars(select(SupplierInvoice).where(SupplierInvoice.tenant_id == tenant_id, SupplierInvoice.status != "draft")):
        try:
            ok = invoice_consistent(db, invoice)
        except (TypeError, ValueError, KeyError):
            ok = False
        if not ok:
            failures += 1
    return failures


def run_consistency_job(db: Session) -> dict[str, int]:
    """Täglich je Mandant mit Lieferantenrechnungen: Invarianten prüfen; ändert nie Daten."""
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope

    stats = {"tenants": 0, "invoices_failed": 0, "failed": 0}
    tenant_ids = sorted(set(db.scalars(select(SupplierInvoice.tenant_id).where(SupplierInvoice.status != "draft").distinct())))
    db.rollback()
    affected = 0
    for tenant_id in tenant_ids:
        try:
            with tenant_scope(db, tenant_id):
                failures = check_tenant(db, tenant_id)
                db.rollback()
        except Exception as exc:  # noqa: BLE001 - nächster Mandant; Fehler sichtbar im Fehlerprotokoll
            db.rollback()
            stats["failed"] += 1
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            continue
        stats["tenants"] += 1
        stats["invoices_failed"] += failures
        if failures:
            affected += 1
    if stats["invoices_failed"] or stats["failed"]:
        raise PayablesIntegrityError(
            f"Lieferantenrechnungen: {stats['invoices_failed']} Abweichungen in {affected} Organisation(en), "
            f"{stats['failed']} Prüfung(en) fehlgeschlagen - nichts korrigiert"
        )
    return stats
