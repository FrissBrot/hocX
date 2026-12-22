"""Nebenläufigkeit: Zahlungserinnerung gleichzeitig zweimal versenden.

``send_proposed`` prüfte «Erinnerung noch vorgeschlagen» am ungesperrt geladenen Stand und reihte
dann den Versand ein. Doppelklick auf «Senden» oder zwei Kassiere gleichzeitig: beide sehen
«proposed», beide reihen eine E-Mail ein - die Person bekommt dieselbe Mahnung doppelt.
Erwartet: die zweite Anfrage wartet und überspringt die inzwischen versendete Erinnerung.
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
from app.models.entities import InvoiceDelivery, InvoiceReminder
from app.services import invoice_reminder_service as rem
from tests.bank_setup import make_open_invoice, setup_book

pytestmark = pytest.mark.serial


@pytest.fixture
def proposed():
    with Session(engine) as setup:
        tenant, bank, book, admin = setup_book(setup, "Mahnung parallel")
        invoice = make_open_invoice(setup, book, admin, overdue_days=12)
        rem.scan(setup, now=rem.datetime.now(rem.TZ).replace(hour=8))
        reminder = setup.scalar(select(InvoiceReminder).where(InvoiceReminder.invoice_id == invoice.id))
        setup.commit()
        data = {"tenant_id": tenant.id, "invoice_id": invoice.id, "reminder": reminder.public_id, "actor": admin.user_id}
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def _send(data) -> int:
    with Session(engine) as db:
        result = rem.send_proposed(
            db, tenant_id=data["tenant_id"], reminder_public_ids=[data["reminder"]], actor_user_id=data["actor"]
        )
        db.commit()
    return result["sent"]


def test_two_parallel_sends_enqueue_one_delivery(proposed):
    data = proposed
    first = Session(engine)
    try:
        assert rem.send_proposed(
            first, tenant_id=data["tenant_id"], reminder_public_ids=[data["reminder"]], actor_user_id=data["actor"]
        )["sent"] == 1
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(_send, data)
            time.sleep(1.0)  # mit Sperre wartet die zweite Anfrage, ohne läuft sie durch
            first.commit()
            second_sent = future.result(timeout=30)
    finally:
        first.close()
    with Session(engine) as check:
        deliveries = check.scalar(select(func.count()).select_from(InvoiceDelivery).where(InvoiceDelivery.invoice_id == data["invoice_id"]))
    assert second_sent == 0 and deliveries == 1, f"Mahnung doppelt eingereiht (Versände: {deliveries})"
