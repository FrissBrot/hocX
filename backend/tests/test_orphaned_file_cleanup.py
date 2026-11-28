"""Job orphaned_file_cleanup (1.6.2): Dateien ohne Bezug werden nach 7 Tagen gelöscht - und nur die."""
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from app.core.storage import ABGABEBOX, MAIN
import app.models  # noqa: F401 - registriert alle Tabellen in Base.metadata
from app.db.base import Base
from app.models.entities import GalleryImage, StoredFile
from app.services import file_eraser, orphaned_file_cleanup

from tests.factories import make_tenant


def _file(db, tenant_id: int, name: str, *, age_days: int) -> StoredFile:
    row = StoredFile(
        tenant_id=tenant_id, original_name=name, storage_path=f"test-orphans/{name}",
        created_at=datetime.now(UTC) - timedelta(days=age_days),
    )
    db.add(row)
    db.flush()
    return row


class _Store:
    """Merkt sich die registrierten Löschungen; «abgabebox/…»-Schlüssel liegen im Abgabebox-Namespace."""

    def __init__(self) -> None:
        self.deleted: list[tuple[str, str]] = []

    def exists(self, namespace: str, key: str) -> bool:
        return namespace == ABGABEBOX and "abgabebox" in key

    def delete(self, db, namespace: str, key: str) -> None:
        self.deleted.append((namespace, key))


def _use_store(monkeypatch) -> _Store:
    store = _Store()
    monkeypatch.setattr(orphaned_file_cleanup, "get_object_store", lambda: store)
    monkeypatch.setattr(file_eraser, "get_object_store", lambda: store)
    return store


def test_removes_only_old_unreferenced_files(db, monkeypatch):
    store = _use_store(monkeypatch)
    tenant = make_tenant(db, "Orphan Tenant")
    old_orphan = _file(db, tenant.id, "alt-verwaist.jpg", age_days=8)
    fresh_orphan = _file(db, tenant.id, "neu-verwaist.jpg", age_days=2)
    in_gallery = _file(db, tenant.id, "galerie.jpg", age_days=30)
    db.add(GalleryImage(tenant_id=tenant.id, stored_file_id=in_gallery.id))
    trashed = _file(db, tenant.id, "papierkorb.jpg", age_days=30)
    trashed.deleted_at = datetime.now(UTC) - timedelta(days=1)
    db.add(GalleryImage(tenant_id=tenant.id, stored_file_id=trashed.id))
    db.commit()
    old_id, fresh_id, gallery_id, trashed_id = old_orphan.id, fresh_orphan.id, in_gallery.id, trashed.id

    result = orphaned_file_cleanup.cleanup(db)

    assert result == {"removed": 1, "failed": 0}
    remaining = set(db.scalars(select(StoredFile.id).execution_options(include_trashed=True)))
    assert old_id not in remaining
    assert {fresh_id, gallery_id, trashed_id} <= remaining
    assert store.deleted == [(MAIN, "test-orphans/alt-verwaist.jpg")]
    audit_tenant = db.execute(
        text("SELECT tenant_id FROM audit_log WHERE action = 'file.orphan_removed' AND entity_id = :id"), {"id": old_id}
    ).scalar_one()
    assert audit_tenant == tenant.id


def test_abgabebox_object_is_deleted_in_its_own_namespace(db, monkeypatch):
    store = _use_store(monkeypatch)
    tenant = make_tenant(db, "Orphan Tenant Abgabebox")
    _file(db, tenant.id, "abgabebox-einreichung.pdf", age_days=10)
    db.commit()

    assert orphaned_file_cleanup.cleanup(db)["removed"] == 1
    assert store.deleted == [(ABGABEBOX, "test-orphans/abgabebox-einreichung.pdf")]


def test_storage_error_keeps_the_file_and_counts_as_failed(db, monkeypatch):
    store = _use_store(monkeypatch)

    def broken(namespace: str, key: str) -> bool:
        raise RuntimeError("Speicher nicht erreichbar")

    store.exists = broken  # type: ignore[method-assign]
    tenant = make_tenant(db, "Orphan Tenant Fehler")
    tenant_id = tenant.id
    _file(db, tenant.id, "bleibt.jpg", age_days=10)
    db.commit()
    # Das Fehlerprotokoll abfangen: der Rollback des Jobs nimmt in der Test-Transaktion auch den
    # Mandanten mit, ein echter Eintrag scheiterte hier am Fremdschlüssel (wie in test_file_trash.py).
    from app.core import error_log

    errors: list[int | None] = []
    monkeypatch.setattr(error_log, "record_system_error", lambda db, exc, tenant_id=None, **kwargs: errors.append(tenant_id))

    assert orphaned_file_cleanup.cleanup(db) == {"removed": 0, "failed": 1}
    assert errors == [tenant_id]
    assert store.deleted == []  # nichts im Speicher zum Löschen vorgemerkt


def test_every_table_that_keeps_a_file_alive_counts_as_reference():
    """Schutz vor Datenverlust: ein neuer Fremdschlüssel auf stored_file, der die Datei festhält
    (RESTRICT/NO ACTION), muss in file_eraser._REFERENCES stehen - sonst hielte der Job eine Datei
    für verwaist, die ein neues Feature noch braucht. CASCADE/SET NULL sind abhängige Daten."""
    from app.models.document_entities import DocumentFile

    known = {(column.table.name, column.name) for column in (*file_eraser._REFERENCES, DocumentFile.stored_file_id)}
    holding = set()
    for table in Base.metadata.tables.values():
        for fk in table.foreign_keys:
            if fk.column.table.name == "stored_file" and (fk.ondelete or "NO ACTION").upper() in ("RESTRICT", "NO ACTION"):
                holding.add((table.name, fk.parent.name))
    assert holding <= known, f"Fremdschlüssel ohne Eintrag in _REFERENCES: {sorted(holding - known)}"
