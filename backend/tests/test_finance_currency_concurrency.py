"""Nebenläufigkeit: Vereinswährung ändern, während ein Konto angelegt wird.

Die Währung gilt für den ganzen Verein (tenant.finance_currency); finance_account.currency_label
ist die Kopie je Konto, die eine Änderung bei allen Konten mitsetzt. Beide Pfade liefen ohne Sperre:

- Konto anlegen las die Währung, während die Änderung noch nicht committet war (alter Wert), und
  legte das Konto erst nach deren UPDATE aller Konten an.
- Umgekehrt sah das UPDATE aller Konten ein gerade angelegtes, noch nicht committetes Konto nicht.

In beiden Fällen blieb ein Konto mit der alten Währung zurück, bis jemand die Währung erneut
änderte. Erwartet: der zweite Request wartet auf den ersten, danach tragen alle Konten die
Vereinswährung.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, select
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from app.api.routes import finance as finance_routes
from app.api.routes import finance_settings as settings_routes
from app.core.db import engine
from app.models import FinanceAccount, Tenant
from app.schemas.finance import FinanceAccountCreate
from tests.factories import make_current_user, make_finance_account, make_tenant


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
def committed_tenant():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Währung parallel")
        make_finance_account(setup, tenant.id, name="Kasse")
        setup.commit()
        tenant_id = tenant.id
    yield tenant_id
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == tenant_id))
        cleanup.commit()


def _change_currency(db: Session, tenant_id: int) -> None:
    settings_routes.update_finance_settings(
        settings_routes.FinanceSettingsWrite(currency="EUR"), db=db, user=make_current_user(tenant_id, role="admin")
    )


def _create_account(db: Session, tenant_id: int) -> None:
    finance_routes.create_account(FinanceAccountCreate(name="Bussenkasse"), db=db, user=make_current_user(tenant_id, role="admin"))


def _run_against_open_first(tenant_id: int, first_action, second_action) -> bool:
    """Der erste Request hat geschrieben, aber noch nicht committet; der zweite läuft parallel auf
    einer eigenen Verbindung. Liefert, ob der zweite gewartet hat."""

    def second():
        with Session(engine) as db:
            second_action(db, tenant_id)

    first = Session(engine)
    original_commit = first.commit
    with ThreadPoolExecutor(1) as pool:
        try:
            first.commit = first.flush
            first_action(first, tenant_id)
            first.commit = original_commit
            future = pool.submit(second)
            blocked = _wait_until_blocked()
            first.commit()
            future.result(timeout=30)
            return blocked
        finally:
            first.commit = original_commit
            first.rollback()
            first.close()


def _state(tenant_id: int) -> tuple[str, dict[str, str]]:
    with Session(engine) as check:
        currency = check.scalar(select(Tenant.finance_currency).where(Tenant.id == tenant_id))
        accounts = dict(
            check.execute(select(FinanceAccount.name, FinanceAccount.currency_label).where(FinanceAccount.tenant_id == tenant_id)).all()
        )
    return currency, accounts


def test_account_created_during_currency_change_gets_new_currency(committed_tenant):
    blocked = _run_against_open_first(committed_tenant, _change_currency, _create_account)
    currency, accounts = _state(committed_tenant)
    assert currency == "EUR"
    assert accounts == {"Kasse": "EUR", "Bussenkasse": "EUR"}
    assert blocked, "Konto anlegen wartet nicht auf die laufende Währungsänderung"


def test_currency_change_during_account_creation_includes_new_account(committed_tenant):
    blocked = _run_against_open_first(committed_tenant, _create_account, _change_currency)
    currency, accounts = _state(committed_tenant)
    assert currency == "EUR"
    assert accounts == {"Kasse": "EUR", "Bussenkasse": "EUR"}
    assert blocked, "Währungsänderung wartet nicht auf das laufende Anlegen des Kontos"
