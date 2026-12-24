"""Traktanden/Text im Editor, während das Protokoll abgeschlossen wird (Bug-Bounty 2026-12-24).

Die Routen prüfen den Status ohne Sperre; der Abschluss hält die Protokollzeile. Wer danach sperrt
(Traktandum anlegen/sortieren, Text speichern), muss den Status nach der Sperre erneut prüfen und mit
409 abbrechen - sonst ändert eine Anfrage das abgeschlossene (signierte) Protokoll."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.routes import protocol_elements as element_routes
from app.core.db import engine
from app.models import Protocol, ProtocolElement
from app.schemas.protocol import ProtocolElementCreate, ProtocolElementOrderUpdate, ProtocolElementUpdate

from tests.factories import make_current_user
from tests.test_protocol_block_close_race import _wait_until_blocked, committed_protocol  # noqa: F401


def _call(data, action: str):
    user = make_current_user(data["tenant_id"], role="admin")
    with Session(engine) as db:
        try:
            if action == "element_add":
                element_routes.create_protocol_element(
                    data["protocol_public_id"], ProtocolElementCreate(title="Spät"), db=db, user=user,
                )
            elif action == "element_order":
                ids = data["element_public_ids"]
                element_routes.put_protocol_element_order(
                    data["protocol_public_id"],
                    ProtocolElementOrderUpdate(element_ids=list(reversed(ids)), expected_element_ids=ids), db=db, user=user,
                )
            elif action == "element_rename":
                element_routes.patch_protocol_element(
                    data["element_public_id"], ProtocolElementUpdate(section_name_snapshot="Spät umbenannt"), db=db, user=user,
                )
        except HTTPException as exc:
            return exc.status_code
        except Exception as exc:  # noqa: BLE001 - die Ausnahme selbst ist der Befund
            return f"ungefangen: {type(exc).__name__}: {exc}"
    return 200


def _order(db: Session, protocol_id: int):
    return list(db.scalars(
        select(ProtocolElement.public_id).where(ProtocolElement.protocol_id == protocol_id).order_by(ProtocolElement.sort_index, ProtocolElement.id)
    ))


@pytest.mark.parametrize("action", ["element_add", "element_order", "element_rename"])
def test_agenda_write_while_protocol_is_closed_returns_409(committed_protocol, monkeypatch, action):  # noqa: F811
    monkeypatch.setattr(element_routes, "enforce_rate_limit", lambda *args, **kwargs: None)
    data = dict(committed_protocol)
    with Session(engine) as s:
        data["protocol_public_id"] = s.scalar(select(Protocol.public_id).where(Protocol.id == data["protocol_id"]))
        data["element_public_ids"] = _order(s, data["protocol_id"])
        before_title = s.scalar(select(ProtocolElement.section_name_snapshot).where(ProtocolElement.id == data["element_id"]))
    pool = ThreadPoolExecutor(1)
    closing = Session(engine)
    try:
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
        count = check.scalar(select(func.count()).select_from(ProtocolElement).where(ProtocolElement.protocol_id == data["protocol_id"]))
        title = check.scalar(select(ProtocolElement.section_name_snapshot).where(ProtocolElement.id == data["element_id"]))
        order = _order(check, data["protocol_id"])
    assert status == 409, f"{action} während Abschluss: {status} (wartete auf Abschluss: {blocked})"
    assert count == len(data["element_public_ids"]) and title == before_title and order == data["element_public_ids"]
