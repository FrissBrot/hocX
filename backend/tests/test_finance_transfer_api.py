"""Buchübergreifende Umbuchung / Innentransfer (Paket 5, 1.18) - Routen und Sperren.

Prüft die Endpunkte ``POST /finance/transfers`` und ``/finance/transfers/{group}/reverse`` sowie dass
ein einzelnes Bein nicht über das normale Buchungs-Storno aufgelöst werden kann (Sperre transfer_leg).
Fachliche Korrektheit/Elimination siehe ``test_finance_transfer_service.py``.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.api.routes import finance as finance_routes
from app.api.routes import finance_transfer as routes
from app.schemas.finance import FinanceTransactionReverse
from app.schemas.finance_transfer import TransferCreate, TransferReverse
from tests.test_finance_transfer_service import TODAY, _flush_triggers, _two_books


def _create(db, admin, main, main_cash, lager, lager_cash, amount="200.00"):
    payload = TransferCreate(
        from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id,
        from_book_id=main.public_id, to_book_id=lager.public_id,
        amount=amount, transaction_date=TODAY, description="Übertrag Lagerkasse",
    )
    return routes.create_transfer(payload, db=db, user=admin)


def test_create_transfer_route_returns_both_legs(db):
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    result = _create(db, admin, main, main_cash, lager, lager_cash)
    _flush_triggers(db)
    assert result.amount_rappen == 20_000
    assert result.out_transaction_id != result.in_transaction_id
    assert result.transfer_group is not None


def test_single_leg_cannot_be_reversed_directly(db):
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    result = _create(db, admin, main, main_cash, lager, lager_cash)
    _flush_triggers(db)
    with pytest.raises(HTTPException) as exc:
        finance_routes.reverse_transaction(result.out_transaction_id, FinanceTransactionReverse(reason="einzeln"), db=db, user=admin)
    assert exc.value.status_code == 409
    detail = exc.value.detail
    code = detail["code"] if isinstance(detail, dict) else getattr(detail, "code", detail)
    assert code == "transfer_leg"


def test_reverse_transfer_route_reverses_both(db):
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    result = _create(db, admin, main, main_cash, lager, lager_cash)
    _flush_triggers(db)
    rev = routes.reverse_transfer(uuid.UUID(str(result.transfer_group)), TransferReverse(reason="Versehen"), db=db, user=admin)
    _flush_triggers(db)
    assert len(rev.reversal_ids) == 2
    assert rev.transfer_group == result.transfer_group


def test_create_transfer_rejects_account_not_in_book_422(db):
    """Bugfix 1.18: ein Konto, das nicht zum mitgesendeten Buch gehört (z. B. nach einem Buchwechsel im
    Formular stehengeblieben), wird mit 422 abgelehnt - nie still im falschen Buch gebucht."""
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    payload = TransferCreate(
        from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id,
        from_book_id=lager.public_id, to_book_id=lager.public_id,  # Von-Buch passt nicht zum Von-Konto
        amount="50.00", transaction_date=TODAY, description="stale",
    )
    with pytest.raises(HTTPException) as exc:
        routes.create_transfer(payload, db=db, user=admin)
    assert exc.value.status_code == 422
    detail = exc.value.detail
    code = detail["code"] if isinstance(detail, dict) else getattr(detail, "code", detail)
    assert code == "from_account_book_mismatch"


def test_reverse_unknown_transfer_group_404(db):
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    with pytest.raises(HTTPException) as exc:
        routes.reverse_transfer(uuid.uuid4(), TransferReverse(reason="unbekannt"), db=db, user=admin)
    assert exc.value.status_code == 404


def test_journal_shows_transfer_counterpart_book(db):
    """Design 1.19 Nr. 90 «Gegenseite»: im Journal trägt jedes Bein den Namen und die ID des anderen Buchs;
    gewöhnliche Buchungen bleiben ohne Gegenseite."""
    from sqlalchemy import select

    from app.api.routes import finance_journal
    from app.models.entities import FinanceTransaction, LedgerEntry

    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    result = _create(db, admin, main, main_cash, lager, lager_cash)
    _flush_triggers(db)
    legs = db.scalars(select(FinanceTransaction).where(FinanceTransaction.transfer_group == result.transfer_group)).all()
    assert len(legs) == 2
    entries = db.scalars(select(LedgerEntry).where(LedgerEntry.finance_transaction_id.in_([leg.id for leg in legs]))).all()
    assert len(entries) == 2
    other = db.scalars(select(LedgerEntry).where(LedgerEntry.book_id == main.id, LedgerEntry.finance_transaction_id.not_in([leg.id for leg in legs]))).all()
    reads = {read.id: read for read in finance_journal._assemble(db, admin, [*entries, *other])}
    for entry in entries:
        read = reads[entry.public_id]
        if entry.book_id == main.id:
            assert (read.transfer_counterpart_book_id, read.transfer_counterpart_book_name) == (lager.public_id, "Lagerkasse")
        else:
            assert read.transfer_counterpart_book_id == main.public_id
            assert read.transfer_counterpart_book_name == main.name
    for entry in other:
        assert reads[entry.public_id].transfer_counterpart_book_id is None
