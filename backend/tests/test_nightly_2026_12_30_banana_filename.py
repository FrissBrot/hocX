"""Banana-Export: Buchname mit Zeichen ausserhalb von Latin-1 darf den Download nicht abstürzen lassen
(Content-Disposition wird als Latin-1 kodiert)."""
from __future__ import annotations

import secrets

from sqlalchemy import select

from app.api.routes import finance_accounting as accounting_routes
from app.api.routes import finance_reports as routes
from app.models.entities import FiscalYear
from app.schemas.accounting import AccountingSettingsWrite
from app.services import finance_book_service, fiscal_year_service
from app.services.event_service import swiss_today
from tests.factories import DEFAULT_TEST_FEATURES, GRANDFATHERED_FEATURES, make_current_user, make_tenant

TODAY = swiss_today()


def test_banana_export_book_name_outside_latin1(db):
    tenant = make_tenant(db, "Banana Name", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    accounting_routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    book = finance_book_service.ensure_default(db, tenant.id)
    book.name = "Kasse € 🎉"
    db.flush()
    fiscal_year_service.ensure_years(db, tenant.id, book.id, upto=TODAY, since=TODAY)
    year = db.scalar(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= TODAY, FiscalYear.end_date >= TODAY))
    response = routes.export_banana(fiscal_year=year.public_id, password=secrets.token_urlsafe(16), book=book.public_id, db=db, user=admin)
    assert response.status_code == 200
    assert response.headers["content-disposition"].isascii()
