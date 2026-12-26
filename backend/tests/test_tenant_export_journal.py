"""Vereinsexport: Journal je Buch im Finanz-Teil (1.19 Finanz-Reste C5).

Unabhängig nachgerechnet: jede Hauptbuchzeile erscheint genau einmal, Summe Soll = Summe Haben = Rohsumme aus
``ledger_line`` (Rappen genau), auch Journalbuchungen ohne Kassenbuch-Buchung (Eröffnung/Storno des Golden-Jahres).
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import text

from app.core.tenant_scope import bind_tenant_scope
from app.services.data_export import tenant as tenant_export
from tests.test_accounting_reports import _setup_jungwacht

pytestmark = pytest.mark.serial


def test_finances_export_contains_journal_per_book_matching_ledger(db):
    tenant, _admin, book, _year, _accounts, _loan = _setup_jungwacht(db)
    raw = db.execute(text(
        "SELECT count(*), coalesce(sum(debit_rappen), 0), coalesce(sum(credit_rappen), 0) FROM ledger_line WHERE book_id = :b"
    ), {"b": book.id}).one()
    bind_tenant_scope(db, tenant.id)
    try:
        sheets = tenant_export._finances(db, tenant.id, "de")
    finally:
        bind_tenant_scope(db, None)
    journal = [s for s in sheets if s.title.startswith("Journal")]
    assert len(journal) == 1, [s.title for s in sheets]
    sheet = journal[0]
    assert sheet.headers[:3] == ["Buchung Nr.", "Datum", "Beschreibung"] or sheet.headers[0] == "Buchung Nr."
    assert len(sheet.rows) == raw[0]
    debit = sum(Decimal(str(r[5])) for r in sheet.rows if r[5] is not None)
    credit = sum(Decimal(str(r[6])) for r in sheet.rows if r[6] is not None)
    assert debit == credit == Decimal(raw[1]) / 100 == Decimal(raw[2]) / 100
    # Kassenblätter bleiben wie bisher
    assert any(s.title == "Kasse" for s in sheets) and any(s.title == "Bank" for s in sheets)


def test_journal_export_is_tenant_scoped(db):
    tenant_a, _a, _book_a, _y, _acc, _l = _setup_jungwacht(db)
    from tests.factories import make_tenant

    other = make_tenant(db, "C5 Leer")
    bind_tenant_scope(db, other.id)
    try:
        sheets = tenant_export._finances(db, other.id, "de")
    finally:
        bind_tenant_scope(db, None)
    assert not [s for s in sheets if s.title.startswith("Journal")]
