"""Nebenläufigkeit: Vorlage wird gelöscht, während eine zweite Anfrage auf deren Zeilensperre wartet.

Autosave, Veröffentlichen, Archivieren usw. sperren die Vorlage mit ``lock_row`` (``SELECT … FOR
UPDATE``). Löscht eine andere Person die Vorlage und schreibt fest, während die Anfrage wartet,
liefert die Sperre keine Zeile mehr. Das war ein rohes ``NoResultFound`` (HTTP 500 samt Eintrag im
Fehlerprotokoll); erwartet ist «nicht gefunden» (404), wie bei einer ohnehin unbekannten ID.

Wie ``test_document_template_delete_race.py`` ohne ``db``-Fixture (echte, festgeschriebene Transaktionen).
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.documents import template_service
from app.documents.layout import TemplateContent
from app.documents.locking import RowGoneError
from app.models import DocumentTemplate
from tests.factories import make_tenant

SIMPLE = {"masters": [{"id": "default"}], "body": [{"type": "text", "id": "t", "content": {"default": [{"t": "text", "v": "Stand"}]}}]}


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def tenant_id():
    session = _session()
    try:
        tenant = make_tenant(session, "Sperre Zeile weg")
        session.commit()
        tid = tenant.id
    finally:
        _close(session)
    yield tid
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": tid})
        connection.commit()


def _wait_until_blocked(timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            waiting = probe.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()"))
            probe.rollback()  # pg_stat_activity ist je Transaktion ein fester Schnappschuss
            if waiting:
                return True
            time.sleep(0.05)
    return False


def test_autosave_waiting_on_deleted_template_is_not_found(tenant_id):
    setup = _session()
    try:
        template, _ = template_service.create_template(setup, tenant_id, name="Weg", document_type="protocol", content=TemplateContent.model_validate(SIMPLE))
        setup.commit()
        template_id = template.id
    finally:
        _close(setup)

    def autosave() -> None:
        session = _session()
        try:
            template_service.save_draft(
                session, session.get(DocumentTemplate, template_id), TemplateContent.model_validate(SIMPLE), expected_lock_version=None, user_id=None
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            _close(session)

    deleter = _session()
    try:
        template_service.delete_template(deleter, deleter.get(DocumentTemplate, template_id))  # Zeile gesperrt/gelöscht, Commit steht aus
        with ThreadPoolExecutor(1) as pool:
            saving = pool.submit(autosave)
            blocked = _wait_until_blocked()
            deleter.commit()
            assert blocked, "Autosave wartet nicht auf die Sperre"
            with pytest.raises(RowGoneError):
                saving.result(timeout=15)
    finally:
        _close(deleter)


def test_row_gone_is_a_404_not_a_500():
    router = APIRouter()

    @router.get("/__row-gone-test")
    def gone():  # pragma: no cover - wird über den Client aufgerufen
        raise RowGoneError()

    from app.main import app

    app.include_router(router)
    try:
        response = TestClient(app, raise_server_exceptions=False).get("/__row-gone-test")
    finally:
        app.router.routes[:] = [route for route in app.router.routes if getattr(route, "path", "") != "/__row-gone-test"]
    assert response.status_code == 404
