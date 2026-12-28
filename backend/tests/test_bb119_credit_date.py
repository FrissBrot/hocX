"""Bug-Bounty 1.19 (Finanzen): Datum einer Gutschrift.

Die Gutschrift mindert Ertrag und MWST an ihrem Datum (MWST-Auswertung 1.19 MW2). Wie die Ausbuchung (M7) darf sie nicht vor
dem Rechnungsdatum, nicht in der Zukunft und - auch im Kassenbuch, wo kein Hauptbuch-Trigger greift - nicht in einem
abgeschlossenen Geschäftsjahr liegen. Sonst änderte sich eine abgeschlossene Periode bzw. stünde eine Minderung vor der Rechnung.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.core.swiss_date import swiss_today
from app.models.entities import FiscalYear
from app.services import fiscal_year_service, invoice_service
from tests.bank_setup import income_pid, make_open_invoice, setup_book

pytestmark = pytest.mark.serial
TODAY = swiss_today()


def _credit(db, inv, admin, on):
    return invoice_service.credit_invoice(db, inv, actor_user_id=admin.user_id, amount_rappen=1000, reason="Kulanz",
                                          credit_date=on)


@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_credit_not_before_issue_date(db, method):
    _tenant, _bank, book, admin = setup_book(db, f"BB Gutschrift vor Rechnung {method}", method=method)
    inv = make_open_invoice(db, book, admin, amount_rappen=4995)
    with pytest.raises(invoice_service.InvoiceError) as exc:
        _credit(db, inv, admin, inv.issue_date - timedelta(days=3))
    assert exc.value.code == "date_before_issue"


@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_credit_not_in_future(db, method):
    _tenant, _bank, book, admin = setup_book(db, f"BB Gutschrift Zukunft {method}", method=method)
    inv = make_open_invoice(db, book, admin, amount_rappen=4995)
    with pytest.raises(invoice_service.InvoiceError) as exc:
        _credit(db, inv, admin, TODAY + timedelta(days=5))
    assert exc.value.code == "date_in_future"


def test_cashbook_credit_not_in_closed_year(db):
    _tenant, _bank, book, admin = setup_book(db, "BB Gutschrift Vorjahr", method="cashbook")
    prior = date(TODAY.year - 1, 12, 20)
    inv = invoice_service.create_draft(
        db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party={"name": "Pia Muster", "postal_code": "9400", "town": "Rorschach", "country": "CH"},
        currency="CHF", message=None, event_public_id=None,
        line_inputs=[{"description": "Beitrag", "quantity": 1, "unit_rappen": 4995, "income_account_id": income_pid(db, book.id)}],
    )
    invoice_service.issue_invoice(db, inv, actor_user_id=admin.user_id, issue_date=prior)
    db.flush()
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=TODAY, since=prior, today=TODAY)
    for year in db.scalars(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= prior)
                           .order_by(FiscalYear.start_date)):
        fiscal_year_service.close_year(db, book.tenant_id, book.id, year.public_id, actor_user_id=admin.user_id, today=TODAY)
    assert fiscal_year_service.closed_year_for(db, book.id, prior) is not None
    with pytest.raises(invoice_service.InvoiceError) as exc:
        _credit(db, inv, admin, prior + timedelta(days=2))
    assert exc.value.code == "fiscal_year_closed"


@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_cancel_of_future_dated_invoice_not_before_issue(db, method):
    """Rechnung mit Rechnungsdatum in 8 Tagen, heute storniert: Stornodatum (MWST-Auswertung, Gegenbuchung) nie vor der
    Ausstellung - sonst stünde die Minderung in einer früheren Periode als die Rechnung."""
    from app.models.entities import LedgerEntry

    _tenant, _bank, book, admin = setup_book(db, f"BB Storno vorausdatiert {method}", method=method)
    issue = TODAY + timedelta(days=8)
    inv = invoice_service.create_draft(
        db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party={"name": "Pia Muster", "postal_code": "9400", "town": "Rorschach", "country": "CH"},
        currency="CHF", message=None, event_public_id=None,
        line_inputs=[{"description": "Beitrag", "quantity": 1, "unit_rappen": 4995, "income_account_id": income_pid(db, book.id)}],
    )
    invoice_service.issue_invoice(db, inv, actor_user_id=admin.user_id, issue_date=issue)
    db.flush()
    invoice_service.cancel_invoice(db, inv, actor_user_id=admin.user_id, reason="doppelt")
    assert inv.cancelled_on >= inv.issue_date == issue
    if inv.cancel_entry_id is not None:
        assert db.get(LedgerEntry, inv.cancel_entry_id).entry_date >= issue
