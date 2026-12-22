"""Nebenläufigkeit: Rechnung zweimal gleichzeitig als bezahlt erfassen.

``add_payment`` (und ``credit_invoice``/``cancel_invoice``) prüften Status und offenen Betrag am
ungesperrt geladenen Stand. Zwei Kassiere (oder Doppelklick, zweites Gerät) können dieselbe offene
Rechnung gleichzeitig voll bezahlen: beide sehen «offen = Rechnungsbetrag», beide buchen. Die Rechnung
ist danach doppelt bezahlt, die Bank trägt die Summe zweimal, der Debitoren-Saldo wird negativ -
die Überzahlungsprüfung («Der Zahlbetrag ist grösser als der offene Betrag») greift nicht.
Erwartet: die zweite Zahlung wartet auf die erste und wird abgelehnt.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import Tenant
from app.models.entities import Invoice, InvoicePayment
from app.services import invoice_service
from app.services.invoice_service import InvoiceError
from tests.test_invoice_service import TODAY, _bank_public, _draft, _invoice, _setup

pytestmark = pytest.mark.serial


def _wait_until_blocked(timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if probe.scalar(sql_text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                return True
            probe.commit()
            time.sleep(0.05)
    return False


@pytest.fixture
def issued_invoice():
    with Session(engine) as setup:
        tenant, bank, book, admin = _setup(setup, "Rechnung parallel", method="cashbook")
        invoice = _invoice(setup, _draft(setup, book, admin, amount_rappen=10000))
        invoice_service.issue_invoice(setup, invoice, actor_user_id=admin.user_id)
        setup.commit()
        data = {
            "tenant_id": tenant.id, "invoice_id": invoice.id, "actor": admin.user_id,
            "bank_public": _bank_public(setup, bank.id),
        }
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def _pay_full(data):
    """Zweite Zahlung über den vollen Betrag auf eigener Verbindung; liefert «abgelehnt» (True/False)."""
    with Session(engine) as db:
        invoice = db.get(Invoice, data["invoice_id"])
        try:
            invoice_service.add_payment(
                db, invoice, actor_user_id=data["actor"], amount_rappen=10000, paid_on=TODAY,
                finance_account_public_id=data["bank_public"],
            )
            db.commit()
        except InvoiceError:
            db.rollback()
            return True
    return False


def test_two_full_payments_in_parallel_book_only_one(issued_invoice):
    data = issued_invoice
    first = Session(engine)
    try:
        # Erste Zahlung gebucht, noch nicht committet (Request läuft).
        invoice = first.get(Invoice, data["invoice_id"])
        invoice_service.add_payment(
            first, invoice, actor_user_id=data["actor"], amount_rappen=10000, paid_on=TODAY,
            finance_account_public_id=data["bank_public"],
        )
        first.flush()
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(_pay_full, data)
            # Mit Sperre wartet die zweite Zahlung; ohne Sperre läuft sie sofort durch (und committet).
            time.sleep(1.0)
            first.commit()
            rejected = future.result(timeout=30)
    finally:
        first.close()

    with Session(engine) as check:
        count = check.scalar(select(func.count()).select_from(InvoicePayment).where(InvoicePayment.invoice_id == data["invoice_id"]))
    assert rejected and count == 1, f"Rechnung doppelt bezahlt (Zahlungen: {count})"
