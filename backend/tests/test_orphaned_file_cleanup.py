"""Job orphaned_file_cleanup (1.6.2): Dateien ohne Bezug werden nach 7 Tagen gelöscht - und nur die,
und erst 24 Stunden nachdem der Job sie zum ersten Mal als verwaist gesehen hat (Security-Review M1)."""
from datetime import UTC, datetime, timedelta

import pytest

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


class _FirstSeen:
    """Merkliste im Speicher statt in Redis (gleiche Schnittstelle wie RedisFirstSeen)."""

    def __init__(self) -> None:
        self.seen: dict[int, float] = {}

    def load(self) -> dict[int, float]:
        return dict(self.seen)

    def mark(self, stored_file_ids: list[int], at: float) -> None:
        for stored_file_id in stored_file_ids:
            self.seen.setdefault(stored_file_id, at)

    def forget(self, stored_file_ids: list[int]) -> None:
        for stored_file_id in stored_file_ids:
            self.seen.pop(stored_file_id, None)


class _BrokenFirstSeen(_FirstSeen):
    def load(self) -> dict[int, float]:
        raise ConnectionError("Redis nicht erreichbar")


@pytest.fixture
def first_seen(monkeypatch) -> _FirstSeen:
    memory = _FirstSeen()
    monkeypatch.setattr(orphaned_file_cleanup, "_first_seen_store", lambda: memory)
    return memory


NOW = datetime.now(UTC)
LATER = NOW + orphaned_file_cleanup.ORPHAN_CONFIRM_AGE + timedelta(minutes=1)


def _cleanup_twice(db) -> dict[str, int]:
    """Erster Lauf merkt sich die Kandidaten, der zweite (24 h später) löscht."""
    first = orphaned_file_cleanup.cleanup(db, now=NOW)
    assert first["removed"] == 0
    return orphaned_file_cleanup.cleanup(db, now=LATER)


def _use_store(monkeypatch) -> _Store:
    store = _Store()
    monkeypatch.setattr(orphaned_file_cleanup, "get_object_store", lambda: store)
    monkeypatch.setattr(file_eraser, "get_object_store", lambda: store)
    return store


def test_removes_only_old_unreferenced_files(db, monkeypatch, first_seen):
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

    result = _cleanup_twice(db)

    assert (result["removed"], result["failed"]) == (1, 0)
    assert old_id not in first_seen.seen  # Merkliste bereinigt
    remaining = set(db.scalars(select(StoredFile.id).execution_options(include_trashed=True)))
    assert old_id not in remaining
    assert {fresh_id, gallery_id, trashed_id} <= remaining
    assert store.deleted == [(MAIN, "test-orphans/alt-verwaist.jpg")]
    audit_tenant = db.execute(
        text("SELECT tenant_id FROM audit_log WHERE action = 'file.orphan_removed' AND entity_id = :id"), {"id": old_id}
    ).scalar_one()
    assert audit_tenant == tenant.id


def test_abgabebox_object_is_deleted_in_its_own_namespace(db, monkeypatch, first_seen):
    store = _use_store(monkeypatch)
    tenant = make_tenant(db, "Orphan Tenant Abgabebox")
    _file(db, tenant.id, "abgabebox-einreichung.pdf", age_days=10)
    db.commit()

    assert _cleanup_twice(db)["removed"] == 1
    assert store.deleted == [(ABGABEBOX, "test-orphans/abgabebox-einreichung.pdf")]


def test_storage_error_keeps_the_file_and_counts_as_failed(db, monkeypatch, first_seen):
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

    result = _cleanup_twice(db)
    assert (result["removed"], result["failed"]) == (0, 1)
    assert errors == [tenant_id]
    assert store.deleted == []  # nichts im Speicher zum Löschen vorgemerkt


# --- Security-Review 1.6.2, M1: «zweimal gesehen» -------------------------------------------------
# Mandanten-Import, Wiederherstellung und Klon übernehmen created_at aus der Quelle und committen
# die stored_file-Zeilen vor den Verweisen: eine importierte Datei ist sofort «älter als 7 Tage»
# und kurz ohne Verweis. Das Alter der Datei allein darf deshalb nie zum Löschen reichen.


def _ids(db) -> set[int]:
    return set(db.scalars(select(StoredFile.id).execution_options(include_trashed=True)))


def test_first_run_never_deletes_and_second_run_after_24h_does(db, monkeypatch, first_seen):
    store = _use_store(monkeypatch)
    tenant = make_tenant(db, "Orphan Tenant Import")
    imported = _file(db, tenant.id, "importiert.jpg", age_days=400)  # created_at aus dem Export
    db.commit()
    file_id = imported.id

    first = orphaned_file_cleanup.cleanup(db, now=NOW)
    assert (first["removed"], first["failed"]) == (0, 0) and first["deferred"] >= 1
    assert file_id in _ids(db) and store.deleted == []
    assert first_seen.seen[file_id] == NOW.timestamp()

    # Kurz vor Ablauf der 24 Stunden: weiterhin nichts
    early = orphaned_file_cleanup.cleanup(db, now=NOW + orphaned_file_cleanup.ORPHAN_CONFIRM_AGE - timedelta(minutes=1))
    assert early["removed"] == 0 and file_id in _ids(db)
    assert first_seen.seen[file_id] == NOW.timestamp()  # die Frist beginnt nicht neu

    second = orphaned_file_cleanup.cleanup(db, now=LATER)
    assert second["removed"] == 1
    assert file_id not in _ids(db)
    assert store.deleted == [(MAIN, "test-orphans/importiert.jpg")]


def test_file_that_gets_a_reference_between_runs_is_never_deleted(db, monkeypatch, first_seen):
    """Der Import legt den Verweis erst nach dem Commit der Datei an: der Lauf dazwischen merkt sie
    sich nur. Sobald der Verweis da ist, ist sie kein Kandidat mehr - auch nicht 24 h später."""
    store = _use_store(monkeypatch)
    tenant = make_tenant(db, "Orphan Tenant Import Verweis")
    imported = _file(db, tenant.id, "wird-verknuepft.jpg", age_days=400)
    db.commit()
    file_id = imported.id

    assert orphaned_file_cleanup.cleanup(db, now=NOW)["removed"] == 0
    assert file_id in first_seen.seen
    db.add(GalleryImage(tenant_id=tenant.id, stored_file_id=file_id))  # _import_gallery_images
    db.commit()

    assert orphaned_file_cleanup.cleanup(db, now=LATER)["removed"] == 0
    assert orphaned_file_cleanup.cleanup(db, now=LATER + timedelta(days=30))["removed"] == 0
    assert file_id in _ids(db) and store.deleted == []
    assert file_id not in first_seen.seen  # vergessen: wird sie später verwaist, beginnt die Frist neu


def test_file_orphaned_again_later_starts_a_new_waiting_period(db, monkeypatch, first_seen):
    _use_store(monkeypatch)
    tenant = make_tenant(db, "Orphan Tenant Erneut")
    row = _file(db, tenant.id, "erneut.jpg", age_days=400)
    db.commit()
    file_id = row.id
    orphaned_file_cleanup.cleanup(db, now=NOW)
    reference = GalleryImage(tenant_id=tenant.id, stored_file_id=file_id)
    db.add(reference)
    db.commit()
    orphaned_file_cleanup.cleanup(db, now=LATER)
    db.delete(reference)
    db.commit()

    much_later = LATER + timedelta(days=3)
    assert orphaned_file_cleanup.cleanup(db, now=much_later)["removed"] == 0  # erste Feststellung nach der Trennung
    assert first_seen.seen[file_id] == much_later.timestamp()
    assert orphaned_file_cleanup.cleanup(db, now=much_later + orphaned_file_cleanup.ORPHAN_CONFIRM_AGE)["removed"] == 1


def test_unreachable_first_seen_store_deletes_nothing(db, monkeypatch):
    """Redis-Ausfall: nichts löschen, kein Fehlschlag - der nächste Lauf versucht es erneut."""
    store = _use_store(monkeypatch)
    broken = _BrokenFirstSeen()
    monkeypatch.setattr(orphaned_file_cleanup, "_first_seen_store", lambda: broken)
    tenant = make_tenant(db, "Orphan Tenant Redis")
    row = _file(db, tenant.id, "redis-weg.jpg", age_days=400)
    db.commit()
    file_id = row.id

    for moment in (NOW, LATER, LATER + timedelta(days=30)):
        result = orphaned_file_cleanup.cleanup(db, now=moment)
        assert (result["removed"], result["failed"]) == (0, 0) and result["deferred"] >= 1
    assert file_id in _ids(db) and store.deleted == []


def test_lost_first_seen_store_restarts_the_waiting_period(db, monkeypatch, first_seen):
    """Redis ohne Snapshot neu gestartet: die Merkliste ist leer, die Frist beginnt neu."""
    _use_store(monkeypatch)
    tenant = make_tenant(db, "Orphan Tenant Neustart")
    row = _file(db, tenant.id, "neustart.jpg", age_days=400)
    db.commit()
    file_id = row.id
    orphaned_file_cleanup.cleanup(db, now=NOW)
    first_seen.seen.clear()

    assert orphaned_file_cleanup.cleanup(db, now=LATER)["removed"] == 0
    assert file_id in _ids(db)


# --- ohne Datenbank: Abgleich der Merkliste und Redis-Anbindung ---------------------------------


def test_confirmed_orphans_marks_new_forgets_stale_and_confirms_old():
    memory = _FirstSeen()
    confirm = orphaned_file_cleanup.ORPHAN_CONFIRM_AGE
    memory.seen = {1: (NOW - confirm).timestamp(), 2: (NOW - confirm + timedelta(seconds=1)).timestamp(), 9: NOW.timestamp() - 5}

    assert orphaned_file_cleanup.confirmed_orphans(memory, [1, 2, 3], NOW) == {1}
    assert set(memory.seen) == {1, 2, 3}  # 9 ist kein Kandidat mehr, 3 ist neu
    assert memory.seen[3] == NOW.timestamp()
    assert memory.seen[2] == (NOW - confirm + timedelta(seconds=1)).timestamp()  # nicht überschrieben


def test_first_seen_from_the_future_or_garbage_never_confirms():
    memory = _FirstSeen()
    memory.seen = {1: (NOW + timedelta(days=2)).timestamp(), 2: -1.0}
    assert orphaned_file_cleanup.confirmed_orphans(memory, [1, 2], NOW) == set()
    assert memory.seen == {1: NOW.timestamp(), 2: NOW.timestamp()}  # verstellte Uhr/Unsinn: Frist beginnt jetzt


def test_store_error_propagates_from_confirmed_orphans():
    with pytest.raises(ConnectionError):
        orphaned_file_cleanup.confirmed_orphans(_BrokenFirstSeen(), [1], NOW)


class _FakeRedis:
    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.ttl: dict[str, int] = {}

    def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    def hsetnx(self, key, field, value):
        self.hashes.setdefault(key, {}).setdefault(field, value)

    def hdel(self, key, *fields):
        for field in fields:
            self.hashes.get(key, {}).pop(field, None)

    def expire(self, key, seconds):
        self.ttl[key] = seconds

    def pipeline(self):
        return self

    def execute(self):
        return []


def test_redis_first_seen_roundtrip(monkeypatch):
    from app.core import redis_client

    fake = _FakeRedis()
    monkeypatch.setattr(redis_client, "get_redis_sync", lambda: fake)
    store = orphaned_file_cleanup.RedisFirstSeen()
    key = orphaned_file_cleanup.FIRST_SEEN_KEY

    store.mark([5, 6], 1000.5)
    store.mark([5], 2000.0)  # HSETNX: die erste Feststellung bleibt
    fake.hashes[key]["kaputt"] = "x"
    fake.hashes[key]["7"] = "kein-zeitpunkt"
    assert store.load() == {5: 1000.5, 6: 1000.5}
    assert fake.ttl[key] == int(orphaned_file_cleanup.FIRST_SEEN_TTL.total_seconds())
    store.forget([5])
    store.forget([])
    assert store.load() == {6: 1000.5}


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
