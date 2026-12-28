"""Bug-Bounty 1.19 (Finanzen): Vollautomatik im Kontoauszug-Abgleich mit einer Zeile im abgeschlossenen Jahr.

Ein sicherer Treffer (Kunden- oder Lieferantenrechnung), dessen Valuta in einem schon abgeschlossenen Geschäftsjahr liegt,
liess die Vollautomatik scheitern - und damit den ganzen Import. Erwartet: die Zeile bleibt Vorschlag, der Rest läuft.
"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from app.core.swiss_date import swiss_today
from app.models.entities import BankStatementLine, FiscalYear
from app.services import bank_match, fiscal_year_service
from app.services import bank_statement_service as bank_svc
from tests.bank_setup import make_open_invoice, setup_book
from tests.test_supplier_invoice_bank import _import, _invoice

pytestmark = pytest.mark.serial
TODAY = swiss_today()
PRIOR = date(TODAY.year - 1, 12, 30)


def _close_prior(db, book, admin):
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=TODAY, since=PRIOR, today=TODAY)
    for year in db.scalars(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= PRIOR)
                           .order_by(FiscalYear.start_date)):
        fiscal_year_service.close_year(db, book.tenant_id, book.id, year.public_id, actor_user_id=admin.user_id, today=TODAY)


def _line(db, record, amount, ref, on, **kw):
    line = BankStatementLine(tenant_id=record.tenant_id, book_id=record.book_id, import_id=record.id,
                             finance_account_id=record.finance_account_id, bank_ref=ref, amount_rappen=amount,
                             currency="CHF", value_date=on, booking_date=on, status="new", **kw)
    db.add(line)
    db.flush()
    line.suggestion = bank_match.match_line(db, line, has_invoicing=True)
    line.status = "suggested"
    db.flush()
    return line


def test_auto_book_skips_lines_in_closed_year(db):
    tenant, bank, book, admin = setup_book(db, "BB Auto Vorjahr")
    customer = make_open_invoice(db, book, admin, amount_rappen=4995)
    supplier = _invoice(db, book, admin, amount=5_000, ref="V-1", iban="CH5604835012345678009")
    _close_prior(db, book, admin)
    record = _import(db, tenant, bank, book)
    old_customer = _line(db, record, 4995, "c-old", PRIOR, reference=customer.reference)
    old_supplier = _line(db, record, -5_000, "s-old", PRIOR, counterparty_iban="CH5604835012345678009", reference=None)
    assert old_customer.suggestion["confidence"] == "exact"
    supplier.reference = None
    booked = bank_svc.auto_book_exact(db, record, actor_user_id=None)
    assert booked == 0
    assert old_customer.status == "suggested" and old_supplier.status == "suggested"
