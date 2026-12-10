"""Nebenläufigkeit beim Einrichten der Bussentarife (zwei Personen, zwei Geräte).

Tarife anlegen und löschen arbeiteten mit «zählen, dann schreiben» ohne Sperre:

- Zwei erste Tarife gleichzeitig: beide zählten 0 Tarife und wollten Standard werden → der zweite
  scheiterte an uq_fine_tariff_group_default (400 «Tariff could not be created» + Fehlerprotokoll).
- Derselbe Name gleichzeitig: uq_fine_tariff_group_tenant_name statt 409 tariff_name_taken.
- Einzigen (Standard-)Tarif löschen, während ein neuer angelegt wird: der neue zählte den alten
  noch mit und wurde nicht Standard, der alte verschwand → kein Standardtarif mehr, Personen ohne
  Tarif haben keinen Betrag.
- Vereinstarif (PUT /fines/tariff) zweimal gleichzeitig zum ersten Mal: Primärschlüssel-Fehler.

Erwartet: der zweite Request wartet auf den ersten und arbeitet auf dessen Stand.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from app.api.routes import fines as fines_routes
from app.api.routes import todo_fines as route
from app.core.db import engine
from app.models import FineTariffGroup, Tenant
from app.models.entities import FineTariff
from app.schemas.fines import FineTariffUpdate
from app.schemas.todo_fines import FineTariffGroupWrite
from tests.factories import DEFAULT_TEST_FEATURES, GRANDFATHERED_FEATURES, make_current_user, make_tenant

FEATURES = DEFAULT_TEST_FEATURES | {"todo_fines"}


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
def tenant_id():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Tarife parallel", features=GRANDFATHERED_FEATURES + ("finance", "todo_fines"))
        setup.commit()
        value = tenant.id
    yield value
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == value))
        cleanup.commit()


def _manager(tenant_id: int):
    return make_current_user(tenant_id, role="admin", features=FEATURES)


def _status_of(call):
    with Session(engine) as db:
        try:
            call(db)
        except HTTPException as exc:
            return exc.status_code, exc.detail
    return 200, None


def _run_against_open_first(first_action, second_call):
    """Der erste Request hat geschrieben, aber noch nicht committet; der zweite läuft parallel auf
    einer eigenen Verbindung. Liefert (Status, Detail) des zweiten."""
    first = Session(engine)
    original_commit = first.commit
    with ThreadPoolExecutor(1) as pool:
        try:
            first.commit = first.flush
            first_action(first)
            first.commit = original_commit
            future = pool.submit(_status_of, second_call)
            _wait_until_blocked()
            first.commit()
            return future.result(timeout=30)
        finally:
            first.commit = original_commit
            first.rollback()
            first.close()


def _groups(tenant_id: int) -> dict[str, bool]:
    with Session(engine) as check:
        return dict(check.execute(select(FineTariffGroup.name, FineTariffGroup.is_default).where(FineTariffGroup.tenant_id == tenant_id)).all())


def test_two_first_tariffs_at_once_both_exist_with_one_default(tenant_id):
    user = _manager(tenant_id)
    status, detail = _run_against_open_first(
        lambda first: route.create_tariff(FineTariffGroupWrite(name="Lernende"), db=first, user=user),
        lambda db: route.create_tariff(FineTariffGroupWrite(name="Vollverdiener"), db=db, user=user),
    )
    assert status == 200, detail
    assert _groups(tenant_id) == {"Lernende": True, "Vollverdiener": False}


def test_same_tariff_name_at_once_returns_name_conflict(tenant_id):
    user = _manager(tenant_id)
    status, detail = _run_against_open_first(
        lambda first: route.create_tariff(FineTariffGroupWrite(name="Lernende"), db=first, user=user),
        lambda db: route.create_tariff(FineTariffGroupWrite(name="Lernende"), db=db, user=user),
    )
    assert status == 409 and detail["code"] == "tariff_name_taken", (status, detail)


def test_tariff_created_while_only_default_is_deleted_becomes_default(tenant_id):
    user = _manager(tenant_id)
    with Session(engine) as setup:
        only = route.create_tariff(FineTariffGroupWrite(name="Alt"), db=setup, user=user)
    status, detail = _run_against_open_first(
        lambda first: route.delete_tariff(only.id, db=first, user=user),
        lambda db: route.create_tariff(FineTariffGroupWrite(name="Neu"), db=db, user=user),
    )
    assert status == 200, detail
    assert _groups(tenant_id) == {"Neu": True}, "nach dem Löschen des Standardtarifs gibt es keinen Standardtarif mehr"


def test_first_club_tariff_saved_twice_at_once(tenant_id):
    user = _manager(tenant_id)
    status, detail = _run_against_open_first(
        lambda first: fines_routes.update_fine_tariff(FineTariffUpdate(amount_late=Decimal("5"), amount_absent=Decimal("10")), db=first, user=user),
        lambda db: fines_routes.update_fine_tariff(FineTariffUpdate(amount_late=Decimal("6"), amount_absent=Decimal("12")), db=db, user=user),
    )
    assert status == 200, detail
    with Session(engine) as check:
        tariff = check.get(FineTariff, tenant_id)
    assert (tariff.amount_late, tariff.amount_absent) == (Decimal("6.00"), Decimal("12.00"))


def test_two_tariffs_set_as_default_at_once_leave_exactly_one_default(tenant_id):
    """«Als Standard setzen» bei zwei Tarifen gleichzeitig: ohne Sperre lief der zweite in den
    Unique-Index des Standardtarifs (400 plus Fehlerprotokoll) bzw. in einen Deadlock."""
    user = _manager(tenant_id)
    with Session(engine) as setup:
        route.create_tariff(FineTariffGroupWrite(name="Basis"), db=setup, user=user)
    with Session(engine) as setup:
        first_group = route.create_tariff(FineTariffGroupWrite(name="Lernende"), db=setup, user=user)
    with Session(engine) as setup:
        second_group = route.create_tariff(FineTariffGroupWrite(name="Vollverdiener"), db=setup, user=user)
    status, detail = _run_against_open_first(
        lambda first: route.update_tariff(first_group.id, FineTariffGroupWrite(name="Lernende", is_default=True), db=first, user=user),
        lambda db: route.update_tariff(second_group.id, FineTariffGroupWrite(name="Vollverdiener", is_default=True), db=db, user=user),
    )
    assert status == 200, detail
    assert _groups(tenant_id) == {"Basis": False, "Lernende": False, "Vollverdiener": True}


def test_tariff_updated_while_deleted_returns_not_found(tenant_id):
    user = _manager(tenant_id)
    with Session(engine) as setup:
        route.create_tariff(FineTariffGroupWrite(name="Basis"), db=setup, user=user)
    with Session(engine) as setup:
        gone = route.create_tariff(FineTariffGroupWrite(name="Weg"), db=setup, user=user)
    status, detail = _run_against_open_first(
        lambda first: route.delete_tariff(gone.id, db=first, user=user),
        lambda db: route.update_tariff(gone.id, FineTariffGroupWrite(name="Weg neu"), db=db, user=user),
    )
    assert status == 404, (status, detail)
    assert _groups(tenant_id) == {"Basis": True}
