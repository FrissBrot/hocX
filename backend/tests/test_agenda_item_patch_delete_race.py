"""Anliegen ändern, während es gelöscht wird.

Der PATCH lädt das Anliegen ohne Sperre und sperrt erst später (lock/with_for_update). Wird das
Anliegen dazwischen gelöscht, verschwindet die Zeile unter dem Request: db.refresh bzw. der UPDATE
scheitern mit einer SQLAlchemy-Ausnahme (500 bzw. 400 samt Fehlerprotokoll). Erwartet wie bei
Terminen (test_event_patch_concurrency): 404 ohne Fehlerprotokoll.
"""

from __future__ import annotations

import time
from datetime import date
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from app.api.routes import agenda_items as route
from app.core.db import engine
from app.models import Tenant
from app.models.entities import AgendaItem, SystemErrorLog
from app.schemas.agenda import AgendaItemUpdate
from tests.factories import make_current_user, make_template, make_tenant


def _wait_until_blocked(timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if probe.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                return True
            time.sleep(0.05)
    return False


@pytest.fixture
def committed_item():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Anliegen parallel")
        template = make_template(setup, tenant.id, "Vorstand")
        item = AgendaItem(tenant_id=tenant.id, template_id=template.id, title="Kasse", schedule_kind="next_meeting", earliest_date=date(2026, 1, 1))
        setup.add(item)
        setup.flush()
        setup.commit()
        data = {"tenant_id": tenant.id, "item_id": item.id, "item_public_id": item.public_id}
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(SystemErrorLog).where(SystemErrorLog.tenant_id == data["tenant_id"]))
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def _patch(data, payload: AgendaItemUpdate):
    user = make_current_user(data["tenant_id"])
    with Session(engine) as db:
        try:
            route.update_agenda_item(data["item_public_id"], payload, db=db, user=user)
        except HTTPException as exc:
            return exc.status_code
        except Exception as exc:  # noqa: BLE001 - die Ausnahme selbst ist der Befund (wäre ein 500)
            return f"ungefangen: {type(exc).__name__}"
    return 200


@pytest.mark.parametrize("with_expected", [False, True])
def test_patch_while_item_is_deleted_returns_404(committed_item, with_expected):
    data = committed_item
    payload = AgendaItemUpdate(title="Neu", expected={"title": "Kasse"} if with_expected else None)
    pool = ThreadPoolExecutor(1)
    first = Session(engine)
    try:
        first.execute(delete(AgendaItem).where(AgendaItem.id == data["item_id"]))  # Löschen läuft, Commit steht aus
        future = pool.submit(_patch, data, payload)
        blocked = _wait_until_blocked()
        first.commit()
        status = future.result(timeout=30)
    finally:
        first.rollback()
        first.close()
        pool.shutdown(wait=True)

    with Session(engine) as check:
        errors = check.query(SystemErrorLog).filter(SystemErrorLog.tenant_id == data["tenant_id"]).count()
    assert status == 404, f"PATCH während Löschen: {status} (blockiert: {blocked})"
    assert errors == 0
