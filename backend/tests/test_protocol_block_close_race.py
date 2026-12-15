"""Blöcke im Editor, während das Protokoll abgeschlossen wird (Bug-Bounty 1.16).

Die Routen prüfen den Status ohne Sperre (_writable_element_or_404 bzw. _block_and_protocol_or_404);
create_block/reorder sperren das Protokoll erst danach. Lief der Abschluss genau dazwischen, wartete
die Sperre auf ihn und der Block entstand trotzdem im abgeschlossenen Protokoll (201). Erwartet: 409
und nichts geändert - wie ausserhalb des Rennens."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app.api.routes import protocol_elements as element_routes
from app.core.db import engine
from app.models import Protocol, ProtocolElementBlock, Template, Tenant
from app.models.entities import SystemErrorLog
from app.schemas.protocol import ProtocolElementBlockCreate, ProtocolElementBlockSettingsUpdate

from tests.factories import make_current_user
from tests.test_protocol_editor_blocks import _blocks, _elements, _setup


def _wait_until_blocked(timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if probe.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                return True
            time.sleep(0.05)
    return False


@pytest.fixture
def committed_protocol():
    with Session(engine) as setup:
        tenant, _template, protocol, _admin = _setup(setup)
        element = _elements(setup, protocol.id)[0]
        blocks = _blocks(setup, element.id)
        data = {
            "tenant_id": tenant.id, "protocol_id": protocol.id, "element_id": element.id,
            "element_public_id": element.public_id, "block_ids": [b.public_id for b in blocks],
            "block_title": blocks[0].block_title_snapshot,
        }
        setup.commit()
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(SystemErrorLog).where(SystemErrorLog.tenant_id == data["tenant_id"]))
        cleanup.execute(delete(Protocol).where(Protocol.tenant_id == data["tenant_id"]))
        cleanup.execute(delete(Template).where(Template.tenant_id == data["tenant_id"]))
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def _call(data, action: str):
    user = make_current_user(data["tenant_id"], role="admin")
    with Session(engine) as db:
        try:
            if action == "add":
                element_routes.create_protocol_element_block(
                    data["element_public_id"], ProtocolElementBlockCreate(element_type="text", title="Spät"), db=db, user=user,
                )
            elif action == "settings":
                element_routes.patch_protocol_element_block_settings(
                    data["block_ids"][0], ProtocolElementBlockSettingsUpdate(block_title="Spät geändert"), db=db, user=user,
                )
        except HTTPException as exc:
            return exc.status_code
        except Exception as exc:  # noqa: BLE001 - die Ausnahme selbst ist der Befund (wäre ein 500)
            return f"ungefangen: {type(exc).__name__}"
    return 200


@pytest.mark.parametrize("action", ["add", "settings"])
def test_block_write_while_protocol_is_closed_returns_409(committed_protocol, monkeypatch, action):
    monkeypatch.setattr(element_routes, "enforce_rate_limit", lambda *args, **kwargs: None)
    data = committed_protocol
    pool = ThreadPoolExecutor(1)
    closing = Session(engine)
    try:
        # Abschluss läuft (Zeilensperre auf dem Protokoll), Commit steht aus
        closing.execute(update(Protocol).where(Protocol.id == data["protocol_id"]).values(status="abgeschlossen"))
        future = pool.submit(_call, data, action)
        blocked = _wait_until_blocked()
        closing.commit()
        status = future.result(timeout=30)
    finally:
        closing.rollback()
        closing.close()
        pool.shutdown(wait=True)

    with Session(engine) as check:
        count = check.scalar(select(func.count()).select_from(ProtocolElementBlock).where(ProtocolElementBlock.protocol_element_id == data["element_id"]))
        title = check.scalar(select(ProtocolElementBlock.block_title_snapshot).where(ProtocolElementBlock.public_id == data["block_ids"][0]))
    assert blocked, "Anfrage hat nicht auf den Abschluss gewartet"
    assert status == 409, f"{action} während Abschluss: {status}"
    assert count == len(data["block_ids"]) and title == data["block_title"]


def test_block_order_after_close_lock_is_rejected():
    """Sortieren: dieselbe Prüfung nach der Sperre im Dienst (ensure_open_after_lock)."""
    from app.services.protocol_block_service import BlockError, ensure_open_after_lock

    with pytest.raises(BlockError) as exc_info:
        ensure_open_after_lock(Protocol(status="abgeschlossen"))
    assert exc_info.value.code == "protocol_closed"
    assert element_routes._block_error(exc_info.value).status_code == 409
    ensure_open_after_lock(Protocol(status="geplant"))
