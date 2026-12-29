"""Rundung auf 5 Rappen für alle Rechnungen und fortlaufende Aufteilung im Kassenbuch (1.19 MW3).

Qualitätsregel Finanzen: jede Zahl unabhängig nachgerechnet - Zahlbetrag mit ``decimal.Decimal`` auf 0.05, gebuchte
Steuer/Rundung im Kassenbuch als kaufmännisch gerundeter Anteil (``Fraction``) direkt aus den Rohbuchungen
(``finance_transaction`` je Kategorie), Hauptbuch direkt aus ``ledger_line``. Eigenschaftstest (Hypothesis) über
beliebige Folgen von Bankzahlung, Rückgängig (auch nicht der letzten Zahlung) und Gutschrift.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text

from app.core.swiss_date import swiss_today
from app.models.entities import BankStatementLine, FinanceTransaction, Invoice, InvoicePayment, LedgerAccount
from app.services import bank_statement_service as bank_svc
from app.services import invoice_service, invoice_vat_service
from tests.camt_fixtures import Entry, Tx, build_camt053
from tests.test_invoice_vat_service import (
    _account,
    _assert_balanced,
    _balance,
    _cashbook_balance,
    _draft,
    _immediate,
    _line,
    _money_balance,
    _rejected,
    _setup,
)

pytestmark = pytest.mark.serial

_BOOK_DAY = swiss_today().replace(day=1)


def ref_payable(gross: int) -> int:
    chf = Decimal(gross) / Decimal(100)
    return int(((chf / Decimal("0.05")).quantize(Decimal(1), rounding=ROUND_HALF_UP) * 5).to_integral_value())


def ref_share(settled: int, part: int, total: int) -> int:
    """Kaufmännisch gerundeter Anteil settled × part / total (Hälfte weg von null), unabhängig über Decimal."""
    if total == 0:
        return 0
    value = Decimal(settled * part) / Decimal(total)
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _category_sum(db, category_id: int | None) -> int:
    if category_id is None:
        return 0
    return int(db.scalar(
        select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0)).where(FinanceTransaction.category_id == category_id)
    ) or 0)


# --- Rechnungen ohne MWST -------------------------------------------------------------------

def test_invoice_without_vat_rounded_booked_credited_independent(db):
    tenant, bank, book, admin = _setup(db, "MW3 ohne MWST", vat=False)
    # 12.34 -> 12.35 (+0.01): Aufrundung = Ertrag «Rundungsdifferenzen»
    up = _draft(db, admin, [_line(db, book, 1_234, None)])
    assert (up.payable_rounding_rappen, up.total_rappen) == (1, 1_235) == (1, ref_payable(1_234))
    assert up.vat_number is None and up.net_rappen is None
    invoice_service.issue_invoice(db, up, actor_user_id=admin.user_id)
    _immediate(db)
    _assert_balanced(db, book.id)
    rounding_account = db.get(LedgerAccount, up.rounding_account_id)
    assert rounding_account.template_key == "rounding_difference" and rounding_account.kind == "income"
    assert _balance(db, _account(db, book.id, "receivables").id) == 1_235
    assert _balance(db, _account(db, book.id, "member_fees").id) == -1_234
    assert _balance(db, rounding_account.id) == -1
    # 12.32 -> 12.30 (−0.02): Abrundung = Soll
    down = _draft(db, admin, [_line(db, book, 616, None, quantity=2)])
    invoice_service.issue_invoice(db, down, actor_user_id=admin.user_id)
    _immediate(db)
    assert (down.payable_rounding_rappen, down.total_rappen) == (-2, 1_230)
    assert _balance(db, rounding_account.id) == -1 + 2
    # PDF: Zwischentotal und Rundungszeile, QR-Betrag = gerundet
    from app.documents.invoice_pdf import _build_data

    data = _build_data(db, down)
    assert data["letter"]["rounding"] == {"lines_label": "Total Positionen", "lines_total": "12.32",
                                          "label": "Rundung auf 5 Rappen", "amount": "-0.02"}
    assert data["letter"]["total"] == data["amount"] == "12.30"
    assert "\r\n12.30\r\nCHF\r\n" in data["qr_payload"]
    # Ohne Rundung (Betrag schon auf 5 Rappen): keine Zeile, kein Konto
    exact = _draft(db, admin, [_line(db, book, 5_000, None)])
    invoice_service.issue_invoice(db, exact, actor_user_id=admin.user_id)
    _immediate(db)
    assert (exact.payable_rounding_rappen, exact.rounding_account_id) == (0, None)
    assert "rounding" not in _build_data(db, exact)["letter"]
    # Teilgutschrift + Rest + Storno: alles wieder genau 0
    invoice_service.credit_invoice(db, up, actor_user_id=admin.user_id, amount_rappen=600, reason="Rabatt")
    invoice_service.credit_invoice(db, up, actor_user_id=admin.user_id, amount_rappen=635, reason="Erlass")
    invoice_service.cancel_invoice(db, down, actor_user_id=admin.user_id, reason="Falsch")
    _immediate(db)
    _assert_balanced(db, book.id)
    for key in ("receivables", "member_fees"):
        assert _balance(db, _account(db, book.id, key).id) == (5_000 if key == "receivables" else -5_000), key
    assert _balance(db, rounding_account.id) == 0
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0
    # Prüflauf erkennt ein falsches Total einer Rechnung ohne MWST
    db.execute(text("SAVEPOINT tamper"))
    try:
        db.execute(text("ALTER TABLE invoice DISABLE TRIGGER USER"))
        db.execute(text("UPDATE invoice SET payable_rounding_rappen = 0, total_rappen = 1235, rounding_account_id = NULL "
                        "WHERE id = :i"), {"i": exact.id})
        db.execute(text("ALTER TABLE invoice ENABLE TRIGGER USER"))
        db.expire_all()
        assert invoice_vat_service.check_tenant(db, tenant.id) == 1
    finally:
        db.execute(text("ROLLBACK TO SAVEPOINT tamper"))


def test_db_rules_for_rounding_without_vat(db):
    _tenant, _bank, book, admin = _setup(db, "MW3 DB", vat=False)
    invoice = _draft(db, admin, [_line(db, book, 1_234, None)])
    for sql, marker in (
        ("UPDATE invoice SET payable_rounding_rappen = 2, total_rappen = 1236 WHERE id = :i", "ck_invoice_vat"),
        ("UPDATE invoice SET payable_rounding_rappen = 6, total_rappen = 1240 WHERE id = :i", "ck_invoice_vat"),
    ):
        with _rejected(db, marker):
            db.execute(text(sql), {"i": invoice.id})
    # Ausstellen ohne Rundung bzw. mit Total ≠ Positionen + Rundung -> HX003
    with _rejected(db, "invoice_rounding_missing"):
        db.execute(text("UPDATE invoice SET payable_rounding_rappen = NULL, total_rappen = 1234, status = 'issued', "
                        "number = 'X-1', issue_date = (now() AT TIME ZONE 'Europe/Zurich')::date WHERE id = :i"), {"i": invoice.id})
    with _rejected(db, "invoice_rounding_lines_mismatch"):
        db.execute(text("UPDATE invoice SET payable_rounding_rappen = 0, total_rappen = 1240, status = 'issued', "
                        "number = 'X-1', issue_date = (now() AT TIME ZONE 'Europe/Zurich')::date WHERE id = :i"), {"i": invoice.id})


def test_rounding_account_created_in_cashbook_without_vat_and_partial_payments_exact(db):
    tenant, bank, book, admin = _setup(db, "MW3 Kasse ohne", method="cashbook", vat=False)
    invoice = _draft(db, admin, [_line(db, book, 1_234, None), _line(db, book, 799, None, key="donations")])
    # 12.34 + 7.99 = 20.33 -> 20.35 (+0.02)
    assert (invoice.payable_rounding_rappen, invoice.total_rappen) == (2, 2_035)
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    bank_public = db.scalar(select(type(bank).public_id).where(type(bank).id == bank.id))
    paid = 0
    for amount in (1, 999, 1_000, 35):
        invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=amount, paid_on=swiss_today(),
                                    finance_account_public_id=bank_public)
        _immediate(db)
        paid += amount
        assert _category_sum(db, invoice.rounding_account_id) == ref_share(paid, 2, 2_035)
        assert invoice_vat_service.check_tenant(db, tenant.id) == 0
    assert invoice.status == "paid"
    assert _category_sum(db, _account(db, book.id, "member_fees").id) == 1_234
    assert _category_sum(db, _account(db, book.id, "donations").id) == 799
    assert _category_sum(db, invoice.rounding_account_id) == 2
    assert _money_balance(db, bank.id) == 2_035 == _cashbook_balance(db, bank.id)


# --- Kassenbuch: Rückgängig einer früheren Bankzahlung ----------------------------------------

def _bank_pay(db, tenant, bank, admin, invoice, amount: int) -> BankStatementLine:
    """Echte Bankzahlung über den Abgleich: Kontoauszug importieren, Zeile bestätigen."""
    chf = f"{amount // 100}.{amount % 100:02d}"
    data = build_camt053([Entry(acct_svcr_ref=f"MW3-{uuid.uuid4().hex[:12]}", booking_date=_BOOK_DAY.isoformat(),
                                value_date=_BOOK_DAY.isoformat(), txs=[Tx(amount=chf, reference=invoice.reference)])])
    record = bank_svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id,
                                       data=data, has_invoicing=True)
    db.flush()
    line = db.scalar(select(BankStatementLine).where(BankStatementLine.import_id == record.id))
    bank_svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    db.flush()
    return line


def _assert_cashbook_reference(db, invoice, book, nets: dict[str, int]):
    """Unabhängig aus den Rohbuchungen: gebuchte Steuer/Rundung = kaufmännischer Anteil des bezahlten Betrags,
    Ertrag = Rest; voll bezahlt = genau die Rechnung."""
    paid = int(db.scalar(select(func.coalesce(func.sum(InvoicePayment.amount_rappen), 0)).where(
        InvoicePayment.invoice_id == invoice.id, InvoicePayment.source != "credit")) or 0)
    total = invoice.total_rappen
    vat = int(invoice.vat_rappen or 0)
    rnd = int(invoice.payable_rounding_rappen or 0)
    tax_booked = _category_sum(db, invoice.vat_account_id)
    rnd_booked = _category_sum(db, invoice.rounding_account_id)
    income_booked = sum(_category_sum(db, _account(db, book.id, key).id) for key in nets)
    assert tax_booked == ref_share(paid, vat, total), (paid, tax_booked)
    assert rnd_booked == ref_share(paid, rnd, total), (paid, rnd_booked)
    assert tax_booked + rnd_booked + income_booked == paid
    if paid == total:
        assert tax_booked == vat and rnd_booked == rnd
        for key, net in nets.items():
            assert _category_sum(db, _account(db, book.id, key).id) == net, key


def test_undo_of_earlier_payment_resplits_exactly(db):
    """Befund der Prüfung zu #651: 10.00 + 8.1 % = 10.81 -> 10.80. A 5.40, B 5.40, A rückgängig, C 5.40:
    vorher Steuer 0.80 statt 0.81 und Rundung 0 statt −0.01; jetzt genau die Rechnung."""
    tenant, bank, book, admin = _setup(db, "MW3 Undo", method="cashbook")
    invoice = _draft(db, admin, [_line(db, book, 1_000, "normal")])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    assert (invoice.vat_rappen, invoice.payable_rounding_rappen, invoice.total_rappen) == (81, -1, 1_080)
    a = _bank_pay(db, tenant, bank, admin, invoice, 540)
    _bank_pay(db, tenant, bank, admin, invoice, 540)
    _immediate(db)
    assert invoice.status == "paid"
    bank_svc.undo_line(db, a, actor_user_id=admin.user_id, today=swiss_today())
    _immediate(db)
    db.refresh(invoice)
    assert invoice.status == "partially_paid"
    _assert_cashbook_reference(db, invoice, book, {"member_fees": 1_000})
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0
    _bank_pay(db, tenant, bank, admin, invoice, 540)
    _immediate(db)
    db.refresh(invoice)
    assert invoice.status == "paid"
    _assert_cashbook_reference(db, invoice, book, {"member_fees": 1_000})
    assert _category_sum(db, invoice.vat_account_id) == 81 and _category_sum(db, invoice.rounding_account_id) == -1
    assert _money_balance(db, bank.id) == 1_080 == _cashbook_balance(db, bank.id)
    # Neuaufteilung: Summe 0 auf dem Geldkonto, Steuer/Rundung ohne Kostenstelle
    resplit = db.scalars(select(FinanceTransaction).where(FinanceTransaction.description.like("%Neuaufteilung%")
                                                         | FinanceTransaction.description.like("MWST Rechnung%")
                                                         | FinanceTransaction.description.like("Rundung Rechnung%"))).all()
    neu = [tx for tx in db.scalars(select(FinanceTransaction).where(FinanceTransaction.description.like("Neuaufteilung%")))]
    reversal = db.scalar(select(InvoicePayment).where(InvoicePayment.invoice_id == invoice.id, InvoicePayment.amount_rappen < 0))
    own = set(reversal.transaction_ids or [])
    correction = [tx for tx in resplit if tx.id in own and tx.reversal_of_id is None]
    assert correction, "Neuaufteilung erwartet (nicht die letzte Zahlung rückgängig)"
    assert sum(int((tx.amount * 100).to_integral_value()) for tx in correction) == 0
    assert all(tx.project_id is None and tx.event_id is None for tx in correction if tx.category_id != _account(db, book.id, "member_fees").id)
    assert neu or correction
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0


def test_integrity_detects_legacy_unbalanced_cashbook(db):
    """Altbestand (Aufteilung ohne Neuaufteilung, wie vor 2080): der Prüflauf meldet die Abweichung."""
    tenant, bank, book, admin = _setup(db, "MW3 Altlast", method="cashbook")
    invoice = _draft(db, admin, [_line(db, book, 1_000, "normal")])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    a = _bank_pay(db, tenant, bank, admin, invoice, 540)
    _bank_pay(db, tenant, bank, admin, invoice, 540)
    _immediate(db)
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0
    # Neuaufteilung entfernen (am Trigger vorbei, nur für den Test) = Stand einer Rückbuchung vor 2080
    bank_svc.undo_line(db, a, actor_user_id=admin.user_id, today=swiss_today())
    _immediate(db)
    db.execute(text("SAVEPOINT legacy"))
    try:
        db.execute(text("ALTER TABLE finance_transaction DISABLE TRIGGER USER"))
        db.execute(text("ALTER TABLE invoice_payment DISABLE TRIGGER USER"))
        db.execute(text("DELETE FROM finance_transaction WHERE description LIKE 'Neuaufteilung%'"))
        db.execute(text("UPDATE invoice_payment SET booked_split = NULL, transaction_ids = NULL WHERE amount_rappen < 0"))
        db.execute(text("ALTER TABLE invoice_payment ENABLE TRIGGER USER"))
        db.execute(text("ALTER TABLE finance_transaction ENABLE TRIGGER USER"))
        db.expire_all()
        assert invoice_vat_service.check_tenant(db, tenant.id) == 1
    finally:
        db.execute(text("ROLLBACK TO SAVEPOINT legacy"))


def test_payment_split_rejected_when_inconsistent(db):
    tenant, bank, book, admin = _setup(db, "MW3 Split DB", method="cashbook")
    invoice = _draft(db, admin, [_line(db, book, 1_000, "normal")])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    line = _bank_pay(db, tenant, bank, admin, invoice, 540)
    payment = db.get(InvoicePayment, line.invoice_payment_id)
    assert payment.booked_split["vat_rappen"] + payment.booked_split["rounding_rappen"] + sum(
        i["rappen"] for i in payment.booked_split["income"]) == 540
    with _rejected(db, "invoice_payment_split_immutable"):
        db.execute(text("UPDATE invoice_payment SET booked_split = NULL WHERE id = :i"), {"i": payment.id})
    income = _account(db, book.id, "member_fees").id
    with _rejected(db, "invoice_payment_split_invalid"):
        db.execute(text(
            "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source, booked_split) "
            "VALUES (:t, :i, 100, (now() AT TIME ZONE 'Europe/Zurich')::date, 'manual', CAST(:s AS jsonb))"),
            {"t": tenant.id, "i": invoice.id, "s": f'{{"income": [{{"account_id": {income}, "rappen": 90}}], "vat_rappen": 9, "rounding_rappen": 0}}'})


# --- Eigenschaftstest: Zahlung / Rückgängig / Gutschrift ----------------------------------------

_OPS = st.lists(st.tuples(st.sampled_from(["pay", "pay", "undo", "credit"]), st.integers(min_value=1, max_value=100),
                          st.integers(min_value=0, max_value=20)), min_size=1, max_size=7)


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(
    units=st.lists(st.tuples(st.integers(min_value=3, max_value=200_000), st.sampled_from(["normal", "reduced", None])),
                   min_size=1, max_size=3),
    vat=st.booleans(),
    ops=_OPS,
)
def test_property_cashbook_pay_undo_credit_sequences(db, units, vat, ops):
    tenant, bank, book, admin = _setup(db, f"MW3 Prop {uuid.uuid4().hex[:10]}", method="cashbook", vat=vat)
    keys = ["member_fees", "donations", "events_income"]
    lines = [_line(db, book, unit, code if vat else None, key=keys[i % 3]) for i, (unit, code) in enumerate(units)]
    invoice = _draft(db, admin, lines)
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    nets: dict[str, int] = {}
    for i, (unit, _code) in enumerate(units):
        nets[keys[i % 3]] = nets.get(keys[i % 3], 0) + unit
    assert invoice.total_rappen == ref_payable(sum(nets.values()) + int(invoice.vat_rappen or 0))
    booked_lines: list[BankStatementLine] = []
    for kind, percent, pick in ops:
        db.refresh(invoice)
        open_amount = invoice.total_rappen - int(db.scalar(select(func.coalesce(func.sum(InvoicePayment.amount_rappen), 0))
                                                           .where(InvoicePayment.invoice_id == invoice.id)) or 0)
        if kind == "undo":
            if not booked_lines:
                continue
            line = booked_lines.pop(pick % len(booked_lines))  # beliebige, nicht nur die letzte Zahlung
            bank_svc.undo_line(db, line, actor_user_id=admin.user_id, today=swiss_today())
        elif open_amount <= 0:
            continue
        elif kind == "pay":
            booked_lines.append(_bank_pay(db, tenant, bank, admin, invoice, max(1, min(open_amount, open_amount * percent // 100))))
        else:
            invoice_service.credit_invoice(db, invoice, actor_user_id=admin.user_id, reason="Test",
                                           amount_rappen=max(1, min(open_amount, open_amount * percent // 100)))
        _immediate(db)
        db.refresh(invoice)
        _assert_cashbook_reference(db, invoice, book, nets)
        assert _money_balance(db, bank.id) == _cashbook_balance(db, bank.id)
        assert invoice_vat_service.check_tenant(db, tenant.id) == 0
    # Gutschriften zurück auf 0? Nein (bleiben) - darum: ohne Gutschrift den Rest bezahlen -> exakt die Rechnung
    credited = int(db.scalar(select(func.coalesce(func.sum(InvoicePayment.amount_rappen), 0)).where(
        InvoicePayment.invoice_id == invoice.id, InvoicePayment.source == "credit")) or 0)
    db.refresh(invoice)
    if credited == 0 and invoice.status != "paid":
        settled = int(db.scalar(select(func.coalesce(func.sum(InvoicePayment.amount_rappen), 0)).where(
            InvoicePayment.invoice_id == invoice.id)) or 0)
        _bank_pay(db, tenant, bank, admin, invoice, invoice.total_rappen - settled)
        _immediate(db)
        db.refresh(invoice)
    if credited == 0:
        assert invoice.status == "paid"
        _assert_cashbook_reference(db, invoice, book, nets)
        assert Fraction(_category_sum(db, invoice.vat_account_id)) == int(invoice.vat_rappen or 0)


def test_undo_of_legacy_payment_without_stored_split(db):
    """Befund der Prüfung: Zahlung ohne gespeicherte Aufteilung (gebucht 2060-2080), danach Rückgängig mit
    Neuaufteilung - der Prüflauf bleibt sauber und die Rechnung endet exakt."""
    tenant, bank, book, admin = _setup(db, "MW3 Legacy Undo", method="cashbook")
    invoice = _draft(db, admin, [_line(db, book, 1_000, "normal")])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    a = _bank_pay(db, tenant, bank, admin, invoice, 540)
    _bank_pay(db, tenant, bank, admin, invoice, 540)
    _immediate(db)
    # Stand vor 2080: Zahlungen ohne gespeicherte Aufteilung (gleiche Buchungen, nur die Spalten leer)
    db.execute(text("ALTER TABLE invoice_payment DISABLE TRIGGER trg_invoice_payment_split_check"))
    db.execute(text("UPDATE invoice_payment SET booked_split = NULL, transaction_ids = NULL WHERE invoice_id = :i"), {"i": invoice.id})
    db.execute(text("ALTER TABLE invoice_payment ENABLE TRIGGER trg_invoice_payment_split_check"))
    db.expire_all()
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0
    bank_svc.undo_line(db, db.get(BankStatementLine, a.id), actor_user_id=admin.user_id, today=swiss_today())
    _immediate(db)
    invoice = db.get(Invoice, invoice.id)
    _assert_cashbook_reference(db, invoice, book, {"member_fees": 1_000})
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0
    _bank_pay(db, tenant, bank, admin, invoice, 540)
    _immediate(db)
    db.refresh(invoice)
    assert invoice.status == "paid"
    _assert_cashbook_reference(db, invoice, book, {"member_fees": 1_000})
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0
