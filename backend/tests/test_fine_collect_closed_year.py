"""Busse kassieren, während das heutige Datum in einem (vorzeitig) abgeschlossenen Geschäftsjahr liegt.

Ein vorzeitiger Abschluss (1.13) sperrt das ganze Jahr bis zum Jahresende, auch die Tage nach heute.
Die Einzugsbuchung trägt das heutige Datum: Das Kassieren muss mit der fachlichen Meldung
``fiscal_year_closed`` (409) abgelehnt werden - wie Buchung anlegen, Wiedereröffnen und Storno -,
nicht erst vom Datenbank-Trigger (HX001) als «400 Fine could not be collected» samt Fehlerprotokoll.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.api.routes import finance_ledger as ledger_routes
from app.api.routes import fines as fine_routes
from app.api.routes import todo_fines as todo_fine_routes
from app.models.entities import AttendanceFine, TodoFine
from app.services.event_service import swiss_today
from tests.factories import DEFAULT_TEST_FEATURES, make_current_user, make_finance_account, make_protocol, make_template, make_tenant

TODAY = swiss_today()


def _closed_early(db, tenant, user):
    ledger_routes.list_fiscal_years(db=db, user=user)
    current = next(year for year in ledger_routes.list_fiscal_years(db=db, user=user) if year.is_current)
    ledger_routes.close_fiscal_year(current.id, db=db, user=user)
    assert current.end_date >= TODAY


def test_collecting_an_attendance_fine_in_an_early_closed_year_is_a_clean_409(db):
    tenant = make_tenant(db, "Busse im geschlossenen Jahr")
    account = make_finance_account(db, tenant.id)
    user = make_current_user(tenant.id, role="admin")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt")
    fine = AttendanceFine(
        protocol_id=protocol.id, participant_name_snapshot="Anna Muster", fine_type="late", amount=Decimal("5.00"), account_id=account.id
    )
    db.add(fine)
    db.flush()
    _closed_early(db, tenant, user)

    with pytest.raises(HTTPException) as exc_info:
        fine_routes.collect_fine(fine.public_id, db=db, user=user)
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "fiscal_year_closed"


def test_collecting_a_todo_fine_in_an_early_closed_year_is_a_clean_409(db):
    tenant = make_tenant(db, "Pendenzen-Busse im geschlossenen Jahr")
    account = make_finance_account(db, tenant.id)
    user = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"todo_fines"}))
    fine = TodoFine(
        tenant_id=tenant.id, participant_name_snapshot="Carla", task_snapshot="Bericht", due_date=TODAY - timedelta(days=5),
        completed_on=TODAY, days_late=5, amount=Decimal("7.50"), account_id=account.id, status="pending",
    )
    db.add(fine)
    db.flush()
    _closed_early(db, tenant, user)

    with pytest.raises(HTTPException) as exc_info:
        todo_fine_routes.collect_todo_fine(fine.public_id, db=db, user=user)
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "fiscal_year_closed"
