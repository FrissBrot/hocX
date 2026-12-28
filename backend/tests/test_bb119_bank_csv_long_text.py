"""Bug-Bounty 1.19 (Finanzen): CSV-Kontoauszug mit langem Buchungstext.

E-Banking-Exporte hängen oft den ganzen Avisierungstext an (mehrere hundert Zeichen). Die Zeile speicherte bis 500
Zeichen als Verwendungszweck, die Datenbank erlaubt 140 (``ck_bank_statement_line_remittance_len``) - der ganze Import
scheiterte mit «Konflikt», statt den Text wie camt zu kürzen.
"""

from __future__ import annotations

from sqlalchemy import select

from app.models.entities import BankStatementLine
from tests.bank_setup import setup_book
from tests.test_bank_csv_import import _import


def test_csv_import_with_long_booking_text(db):
    tenant, bank, _book, admin = setup_book(db, "BB C4 Langtext")
    text = "Gutschrift QR-Zahlung " + "Mitteilung des Auftraggebers sehr lang " * 10
    assert len(text) > 140
    data = f"Buchungsdatum;Text;Betrag\n02.11.2026;{text};49.95\n03.11.2026;Spende;20.00\n".encode()
    record = _import(db, tenant, bank, admin, data)
    db.flush()
    lines = list(db.scalars(select(BankStatementLine).where(BankStatementLine.import_id == record.id).order_by(BankStatementLine.id)))
    assert [line.amount_rappen for line in lines] == [4_995, 2_000]
    assert lines[0].remittance == text[:140]
