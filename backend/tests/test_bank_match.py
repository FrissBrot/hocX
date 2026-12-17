"""Abgleich-Regeln (F6, bank_match): die fünf Fälle, unabhängig nachgerechnet, mit Mandantentrennung
und Buch-Scoping. Die Zeilen sind flüchtige Objekte (match_line ist eine reine Lesefunktion)."""

from __future__ import annotations

import pytest

from app.models.entities import BankStatementLine
from app.services import bank_match, finance_book_service, invoice_service, ledger_service
from tests.bank_setup import make_open_invoice, setup_book

pytestmark = pytest.mark.serial


def _line(tenant_id, book_id, account_id, *, amount, reference=None, name=None, remittance=None, currency="CHF"):
    return BankStatementLine(
        tenant_id=tenant_id, book_id=book_id, finance_account_id=account_id, bank_ref="x",
        amount_rappen=amount, currency=currency, reference=reference, counterparty_name=name, remittance=remittance,
    )


def _open(db, invoice):
    return invoice.total_rappen - sum(p.amount_rappen for p in invoice_service.payments_of(db, invoice.id))


def test_rule1_exact_reference_and_amount(db):
    tenant, bank, book, admin = setup_book(db, "Match A")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995)
    line = _line(tenant.id, book.id, bank.id, amount=4995, reference=inv.reference)
    s = bank_match.match_line(db, line, has_invoicing=True)
    assert s["confidence"] == "exact" and s["reason"] == "reference_exact"
    assert s["type"] == "invoice_payment" and s["cross_book"] is False
    assert s["open_rappen"] == _open(db, inv) == 4995
    assert bank_match.confidence_bucket(s) == "clear"


def test_rule2_partial_underpayment(db):
    tenant, bank, book, admin = setup_book(db, "Match B")
    inv = make_open_invoice(db, book, admin, amount_rappen=10000)
    line = _line(tenant.id, book.id, bank.id, amount=4000, reference=inv.reference)
    s = bank_match.match_line(db, line, has_invoicing=True)
    assert s["confidence"] == "unclear" and s["reason"] == "reference_partial"
    assert s["open_rappen"] == 10000
    assert bank_match.confidence_bucket(s) == "review"


def test_rule2_overpayment(db):
    tenant, bank, book, admin = setup_book(db, "Match C")
    inv = make_open_invoice(db, book, admin, amount_rappen=4000)
    line = _line(tenant.id, book.id, bank.id, amount=5000, reference=inv.reference)
    s = bank_match.match_line(db, line, has_invoicing=True)
    assert s["confidence"] == "unclear" and s["reason"] == "reference_overpaid"


def test_rule3_double_payment_on_paid_invoice(db):
    tenant, bank, book, admin = setup_book(db, "Match D")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995)
    # vollständig bezahlen -> status paid
    invoice_service.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=4995,
                                paid_on=inv.due_date, finance_account_public_id=bank.public_id, source="manual")
    db.refresh(inv)
    assert inv.status == "paid"
    line = _line(tenant.id, book.id, bank.id, amount=4995, reference=inv.reference)
    s = bank_match.match_line(db, line, has_invoicing=True)
    assert s["confidence"] == "unclear" and s["reason"] == "reference_double"


def test_rule4_name_and_amount_unique(db):
    tenant, bank, book, admin = setup_book(db, "Match E")
    inv = make_open_invoice(db, book, admin, amount_rappen=7000, name="Hans Beispiel")
    line = _line(tenant.id, book.id, bank.id, amount=7000, name="hans   beispiel")  # gefaltet gleich
    s = bank_match.match_line(db, line, has_invoicing=True)
    assert s["confidence"] == "probable" and s["reason"] == "name_amount"
    assert s["invoice_number"] == inv.number


def test_rule4_ambiguous_name_falls_through(db):
    tenant, bank, book, admin = setup_book(db, "Match F")
    make_open_invoice(db, book, admin, amount_rappen=7000, name="Max Gleich")
    make_open_invoice(db, book, admin, amount_rappen=7000, name="Max Gleich")
    line = _line(tenant.id, book.id, bank.id, amount=7000, name="Max Gleich")
    s = bank_match.match_line(db, line, has_invoicing=True)
    assert s["type"] == "simple_booking"  # mehrdeutig -> keine Rechnung


def test_rule5_bank_fee_pattern(db):
    tenant, bank, book, admin = setup_book(db, "Match G")
    line = _line(tenant.id, book.id, bank.id, amount=-250, remittance="Kontoführungsgebühr Q1")
    s = bank_match.match_line(db, line, has_invoicing=True)
    assert s["type"] == "simple_booking" and s["reason"] == "bank_fee" and s["confidence"] == "probable"


def test_rule5_no_match(db):
    tenant, bank, book, admin = setup_book(db, "Match H")
    line = _line(tenant.id, book.id, bank.id, amount=333, remittance="Unbekannt")
    s = bank_match.match_line(db, line, has_invoicing=True)
    assert s["reason"] == "no_match"
    assert bank_match.confidence_bucket(s) == "unassigned"


def test_tenant_isolation_reference_not_found(db):
    # Rechnung in Mandant B; Zeile in Mandant A mit B's Referenz findet nie die fremde Rechnung.
    _, _, book_b, admin_b = setup_book(db, "Tenant B")
    inv_b = make_open_invoice(db, book_b, admin_b, amount_rappen=4995)
    tenant_a, bank_a, book_a, _ = setup_book(db, "Tenant A")
    line = _line(tenant_a.id, book_a.id, bank_a.id, amount=4995, reference=inv_b.reference)
    s = bank_match.match_line(db, line, has_invoicing=True)
    assert s["type"] == "simple_booking"  # fremde Referenz nicht gefunden


def test_cross_book_reference_match(db):
    # Zwei Bücher desselben Mandanten: Geld landet auf Konto von Buch A, Rechnung liegt in Buch B.
    tenant, bank_a, book_a, admin = setup_book(db, "Cross")
    book_b = finance_book_service.create_book(db, tenant.id, name="Lager", method="double", chart="jugendverein", currency="CHF", actor_user_id=admin.user_id)
    ledger_service.apply_template(db, book_b.id, "jugendverein")
    book_b.qr_iban = "CH4431999123000889012"
    db.flush()
    inv_b = make_open_invoice(db, book_b, admin, amount_rappen=4995)
    line = _line(tenant.id, book_a.id, bank_a.id, amount=4995, reference=inv_b.reference)
    s = bank_match.match_line(db, line, has_invoicing=True)
    assert s["confidence"] == "exact" and s["cross_book"] is True


def test_eur_reference_not_matched_to_chf_invoice(db):
    # M2: Fremdwährung wird nie 1:1 gegen eine CHF-Rechnung als Treffer gewertet.
    tenant, bank, book, admin = setup_book(db, "Match EUR")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995)
    line = _line(tenant.id, book.id, bank.id, amount=4995, reference=inv.reference, currency="EUR")
    s = bank_match.match_line(db, line, has_invoicing=True)
    assert s["type"] == "simple_booking"


def test_no_invoicing_feature_only_simple(db):
    tenant, bank, book, admin = setup_book(db, "NoInv")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995)
    line = _line(tenant.id, book.id, bank.id, amount=4995, reference=inv.reference)
    s = bank_match.match_line(db, line, has_invoicing=False)
    assert s["type"] == "simple_booking"  # ohne Rechnungsmodul kein Rechnungsabgleich
