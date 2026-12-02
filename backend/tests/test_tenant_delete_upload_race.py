"""Nebenläufigkeit: Mandant wird gelöscht, während noch eine Datei hochgeladen wird.

``AdminTenantService.delete_tenant`` merkt sich zuerst die Speicherobjekte aller Dateien des
Mandanten, löscht dann die Zeilen (Kaskade) und räumt nach dem Commit genau die gemerkten Objekte
ab. Die Mandantenzeile selbst war dabei nicht gesperrt: Schreibt ein Upload seine ``stored_file``
-Zeile fest, nachdem die Liste gelesen wurde, verschwindet die Zeile per Kaskade mit - ihr Objekt
steht aber nicht auf der Liste und bleibt für immer im Speicher (Personendaten eines gelöschten
Vereins, kein Job findet es mehr). Erwartet: Kein Upload kann sich zwischen Liste und Löschung
schieben; entweder steht seine Datei auf der Liste, oder er scheitert.

Ohne ``db``-Fixture: zwei echte Transaktionen, der Upload läuft in einem Thread.
"""
from __future__ import annotations

import threading

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import StoredFile
from app.services import admin_tenant_service as module
from app.services.admin_tenant_service import AdminTenantService
from tests.factories import make_tenant

LATE_KEY = "uploads/wettlauf/spaet-hochgeladen.jpg"


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def tenant():
    session = _session()
    try:
        row = make_tenant(session, "Löschen-Wettlauf Verein")
        session.add(StoredFile(tenant_id=row.id, original_name="alt.jpg", mime_type="image/jpeg", storage_path="uploads/wettlauf/alt.jpg", file_size_bytes=10))
        session.commit()
        values = (row.id, row.public_id)
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.execute(text("DELETE FROM erasure_journal WHERE tenant_public_id = :pid"), {"pid": values[1]})
        connection.commit()


@pytest.mark.owner_setup(reason="Vorbereitung oder Aufräumen ändert append-only-Protokolle (audit_log, erasure_journal)")
def test_upload_committed_during_tenant_delete_is_not_left_in_storage(tenant, monkeypatch):
    tenant_id, _public_id = tenant
    upload: dict = {}
    deleted_keys: list[str] = []

    def late_upload() -> None:
        session = _session()
        try:
            session.add(StoredFile(tenant_id=tenant_id, original_name="spaet.jpg", mime_type="image/jpeg", storage_path=LATE_KEY, file_size_bytes=10))
            session.commit()
            upload["committed"] = True
        except Exception as exc:  # noqa: BLE001 - erwartet nach dem Fix: der Mandant ist weg
            session.rollback()
            upload["error"] = exc
        finally:
            _close(session)

    real_drop = module.photo_album_service.drop_items_for_files

    def drop_and_let_upload_in(db, public_ids):
        # Die Liste der Speicherobjekte ist gelesen, gelöscht ist noch nichts: jetzt kommt der Upload.
        worker = threading.Thread(target=late_upload)
        worker.start()
        worker.join(timeout=2)
        upload["thread"] = worker
        return real_drop(db, public_ids)

    monkeypatch.setattr(module.photo_album_service, "drop_items_for_files", drop_and_let_upload_in)
    monkeypatch.setattr(AdminTenantService, "_delete_object_quietly", lambda self, db, namespace, key: deleted_keys.append(key) or True)
    monkeypatch.setattr(AdminTenantService, "_remove_tenant_directories", lambda self, db, tenant_id: None)

    deleter = _session()
    try:
        assert AdminTenantService().delete_tenant(deleter, tenant_id) is not None
    finally:
        _close(deleter)
    upload["thread"].join(timeout=30)
    assert not upload["thread"].is_alive()

    assert "uploads/wettlauf/alt.jpg" in deleted_keys
    assert not upload.get("committed") or LATE_KEY in deleted_keys, "Objekt eines gelöschten Vereins bleibt im Speicher"
