"""Nebenläufigkeit (Finanz-Nacharbeit K-a): Konto archivieren, während es gleichzeitig einer Tätigkeit als
Ertragskonto zugewiesen wird.

Beide Wege prüften ohne Sperre: das Archivieren sah die noch nicht committete Zuweisung nicht
(``ensure_not_activity_account``), die Zuweisung sah das noch nicht committete Archivieren nicht
(``time_service._resolve_account`` und Trigger HX006). Beide gingen durch - die Tätigkeit zeigte danach auf ein
archiviertes Konto, und die Verrechnung lehnte jede ihrer Zeilen ab. Erwartet: wer zweitens kommt, wartet auf den
ersten und wird abgelehnt - in beiden Reihenfolgen.

Echte, getrennte Verbindungen mit committeten Testdaten (wie ``test_invoice_payment_concurrency.py``); nur
erfundene Testdaten.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import Tenant
from app.models.entities import LedgerAccount
from app.models.time_entities import ActivityType
from app.services import accounting_service, ledger_service, time_service
from tests.test_project_billing import _org

pytestmark = pytest.mark.serial


def _wait_until_blocked(timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if probe.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                return True
            probe.commit()
            time.sleep(0.05)
    return False


@pytest.fixture
def committed_org():
    with Session(engine) as setup:
        org = _org(setup, "Konto Rennen")
        account = setup.scalar(select(LedgerAccount).where(LedgerAccount.book_id == org["book"].id,
                                                          LedgerAccount.template_key == "donations"))
        activity = setup.scalar(select(ActivityType).where(ActivityType.public_id == org["montage"].id))
        data = {"tenant_id": org["tenant"].id, "user": org["user"], "account_id": account.id,
                "account_public": account.public_id, "activity_id": activity.id}
        setup.commit()
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def _assign(db: Session, data) -> None:
    row = db.get(ActivityType, data["activity_id"])
    time_service.update_activity(db, data["user"], row, values={"income_account_id": data["account_public"]},
                                 lock_version=row.lock_version)
    db.flush()


def _assign_in_thread(data):
    """Zuweisen auf eigener Verbindung; liefert den Fehlercode oder «ok»."""
    with Session(engine) as db:
        try:
            _assign(db, data)
            db.commit()
        except time_service.TimeError as exc:
            db.rollback()
            return exc.code
    return "ok"


def _archive(db: Session, data, path: str) -> None:
    account = db.get(LedgerAccount, data["account_id"])
    if path == "chart":
        accounting_service.update_account(db, account, fields={"is_archived"}, name=None, number=None, parent_id=None,
                                          description=None, is_archived=True)
    else:
        ledger_service.update_category(db, account, fields={"is_archived"}, name=None, number=None, is_archived=True)
    db.flush()


def _archive_in_thread(data, path: str):
    with Session(engine) as db:
        try:
            _archive(db, data, path)
            db.commit()
        except ledger_service.LedgerError as exc:
            db.rollback()
            return exc.code
    return "ok"


def _state(data) -> tuple[bool, int | None]:
    with Session(engine) as check:
        archived = check.scalar(select(LedgerAccount.is_archived).where(LedgerAccount.id == data["account_id"]))
        income = check.scalar(select(ActivityType.income_account_id).where(ActivityType.id == data["activity_id"]))
    return bool(archived), income


@pytest.mark.parametrize("path", ["chart", "category"])
def test_assign_waits_for_archive_and_is_rejected(committed_org, path):
    """Archivieren zuerst (noch nicht committet): die Zuweisung wartet und wird danach abgelehnt (422)."""
    data = committed_org
    first = Session(engine)
    try:
        _archive(first, data, path)
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(_assign_in_thread, data)
            assert _wait_until_blocked(), "Zuweisung wartet nicht auf das Archivieren"
            first.commit()
            result = future.result(timeout=30)
    finally:
        first.close()
    assert result == "income_account_invalid"
    assert _state(data) == (True, None)


@pytest.mark.parametrize("path", ["chart", "category"])
def test_archive_waits_for_assign_and_is_rejected(committed_org, path):
    """Zuweisen zuerst (noch nicht committet): das Archivieren wartet und wird danach abgelehnt (409)."""
    data = committed_org
    first = Session(engine)
    try:
        _assign(first, data)
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(_archive_in_thread, data, path)
            assert _wait_until_blocked(), "Archivieren wartet nicht auf die Zuweisung"
            first.commit()
            result = future.result(timeout=30)
    finally:
        first.close()
    assert result == "activity_account_in_use"
    assert _state(data) == (False, data["account_id"])
