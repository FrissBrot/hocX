"""Hintergrundjobs der Rechnungsstellung respektieren das Abo-Feature «invoicing».

Alle Routen verlangen ``require_feature(user, F.INVOICING)`` (Schreiben: voll gebucht). Die Jobs
``finance_reminders`` (Zahlungserinnerung, im Auto-Modus sofort als E-Mail an die Kundschaft) und
``finance_invoice_dispatch`` liefen ohne Konto und prüften das Feature nie: nach einem Downgrade
(Feature entfernt oder nur lesend) gingen weiter automatisch Mails an Rechnungsempfänger."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select

from app.models.entities import InvoiceDelivery, InvoiceReminder, TenantFeature
from app.services import invoice_reminder_service as rem
from app.services.invoice_reminder_service import TZ
from tests.bank_setup import make_open_invoice, setup_book

pytestmark = pytest.mark.serial


def _at() -> datetime:
    return datetime.now(TZ).replace(hour=8, minute=0, second=0, microsecond=0)


def _auto_invoice(db, name):
    tenant, _bank, book, admin = setup_book(db, name)
    book.reminder_mode = "auto"
    db.flush()
    return tenant, make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12)


@pytest.mark.parametrize("access", ["removed", "read_only"])
def test_reminder_scan_skips_tenant_without_full_invoicing(db, access):
    tenant, inv = _auto_invoice(db, f"Rem Feat {access}")
    row = db.scalar(select(TenantFeature).where(TenantFeature.tenant_id == tenant.id, TenantFeature.feature_code == "invoicing"))
    if access == "removed":
        db.delete(row)
    else:
        row.access = "read_only"
    db.flush()

    rem.scan(db, now=_at())

    assert db.scalars(select(InvoiceReminder).where(InvoiceReminder.invoice_id == inv.id)).all() == []
    assert db.scalars(select(InvoiceDelivery).where(InvoiceDelivery.invoice_id == inv.id)).all() == []


def test_reminder_scan_still_works_with_invoicing(db):
    tenant, inv = _auto_invoice(db, "Rem Feat ok")
    rem.scan(db, now=_at())
    assert len(db.scalars(select(InvoiceReminder).where(InvoiceReminder.invoice_id == inv.id)).all()) == 1
