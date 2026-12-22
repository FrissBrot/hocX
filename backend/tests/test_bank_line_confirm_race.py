"""Nebenläufigkeit: Kontoauszugszeile gleichzeitig zweimal bestätigen / rückgängig machen.

``confirm_line`` prüfte «noch nicht entschieden» am ungesperrt geladenen Stand. Doppelklick auf
«Bestätigen» (oder zwei Kassiere) buchte dieselbe Zeile zweimal: zwei Buchungen für eine
Bankbewegung, der Kassenstand weicht vom Konto ab; die Zeile verweist nur auf die zweite.
Erwartet: die zweite Anfrage wartet und lehnt ab («bereits entschieden»).
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import Tenant
from app.models.entities import BankStatementLine, FinanceTransaction, LedgerAccount
from app.services import bank_statement_service as svc
from tests.bank_setup import setup_book
from tests.camt_fixtures import Entry, Tx, build_camt053

pytestmark = pytest.mark.serial


@pytest.fixture
def open_line():
    with Session(engine) as setup:
        tenant, bank, book, admin = setup_book(setup, "Bankzeile parallel")
        data = build_camt053([Entry(acct_svcr_ref="FEE-9", txs=[Tx(amount="2.50", credit=False, remittance="Kontoführungsgebühr")])])
        record = svc.import_statement(
            setup, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id, data=data, has_invoicing=True
        )
        setup.flush()
        line = setup.scalar(select(BankStatementLine).where(BankStatementLine.import_id == record.id))
        expense = setup.scalar(select(LedgerAccount.public_id).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == "other_expense"))
        setup.commit()
        values = {"tenant_id": tenant.id, "line_id": line.id, "bank_id": bank.id, "actor": admin.user_id, "category": expense}
    yield values
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == values["tenant_id"]))
        cleanup.commit()


def _confirm(values) -> bool:
    """True, wenn abgelehnt."""
    with Session(engine) as db:
        line = db.get(BankStatementLine, values["line_id"])
        try:
            svc.confirm_line(db, line, actor_user_id=values["actor"], has_invoicing=True, category_public_id=values["category"])
            db.commit()
        except svc.BankStatementError:
            db.rollback()
            return True
    return False


def test_confirming_a_line_twice_in_parallel_books_once(open_line):
    values = open_line
    first = Session(engine)
    try:
        line = first.get(BankStatementLine, values["line_id"])
        svc.confirm_line(first, line, actor_user_id=values["actor"], has_invoicing=True, category_public_id=values["category"])
        first.flush()
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(_confirm, values)
            time.sleep(1.0)  # mit Sperre wartet die zweite Anfrage, ohne läuft sie durch
            first.commit()
            rejected = future.result(timeout=30)
    finally:
        first.close()
    with Session(engine) as check:
        count = check.scalar(select(func.count()).select_from(FinanceTransaction).where(FinanceTransaction.account_id == values["bank_id"]))
    assert rejected and count == 1, f"Bankzeile doppelt gebucht (Buchungen: {count})"
