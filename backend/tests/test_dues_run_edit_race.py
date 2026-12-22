"""Nebenläufigkeit: Beitragslauf ändern, während er zum Ausstellen freigegeben wird.

``set_item``/``recompute``/``delete_run``/``request_issue`` prüften den Laufstatus am ungesperrt
geladenen Stand. Gibt eine Kassierin den Lauf frei (Vorschau-Hash bestätigt), während eine zweite
Person einen Betrag ändert oder eine Zeile ausschliesst, landet die Änderung im bereits freigegebenen
Lauf: der Job stellt Rechnungen mit Beträgen aus, die niemand in der Vorschau bestätigt hat.
Erwartet: die Änderung wartet, sieht «issuing» und wird abgelehnt.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import Tenant
from app.models.entities import DuesRun, DuesRunItem
from app.services import dues_service
from tests.factories import assign_roles
from tests.test_dues_service import _fiscal_year, _make_role_type, _member, _setup

pytestmark = pytest.mark.serial


@pytest.fixture
def ready_run():
    with Session(engine) as setup:
        tenant, book, admin = _setup(setup, "Lauf parallel")
        member = _member(setup, tenant.id, "A", email="a-lauf@example.com")
        assign_roles(setup, member, "president")
        dues_type = _make_role_type(setup, tenant, book, admin, role="president", amount=5000)
        year = _fiscal_year(setup, tenant.id, book.id)
        run = dues_service.create_run(
            setup, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, title="Lauf",
            fiscal_year_public_id=year.public_id, dues_type_public_ids=[dues_type.public_id], is_followup=False,
            issue_date=None, due_date=None,
        )
        item = setup.scalar(select(DuesRunItem).where(DuesRunItem.run_id == run.id))
        setup.commit()
        values = {
            "tenant_id": tenant.id, "run_id": run.id, "item": item.public_id, "item_id": item.id,
            "actor": admin.user_id, "hash": run.preview_hash,
        }
    yield values
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == values["tenant_id"]))
        cleanup.commit()


def _change_amount(values) -> None:
    with Session(engine) as db:
        run = db.get(DuesRun, values["run_id"])
        try:
            dues_service.set_item(db, run, values["item"], actor_user_id=values["actor"], amount_rappen=99000)
            db.commit()
        except dues_service.DuesError:
            db.rollback()


def test_amount_change_is_rejected_once_run_is_released(ready_run):
    values = ready_run
    first = Session(engine)
    try:
        run = first.get(DuesRun, values["run_id"])
        dues_service.request_issue(first, run, actor_user_id=values["actor"], preview_hash=values["hash"])
        first.flush()
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(_change_amount, values)
            time.sleep(1.0)  # mit Sperre wartet die Änderung, ohne läuft sie bis zum Lauf-UPDATE
            first.commit()
            future.result(timeout=30)
    finally:
        first.close()
    with Session(engine) as check:
        item = check.get(DuesRunItem, values["item_id"])
        run = check.get(DuesRun, values["run_id"])
        assert (run.status, item.amount_rappen) == ("issuing", 5000), "Betrag im freigegebenen Lauf geändert"
