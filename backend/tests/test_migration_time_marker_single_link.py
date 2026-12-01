"""Migration 0355: Bestand von n:m (auto/confirmed/rejected) auf die kürzesten passenden Aktivitäten.

Ablauf im Test: downgrade (Stand 0300, alte Regel «alle Treffer»), alte Entscheide anlegen,
upgrade - alles in der zurückgerollten Testtransaktion."""

from __future__ import annotations

import importlib.util
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from app.models.entities import StoredFile
from app.services.connections import markers
from tests.factories import make_tenant

BACKEND_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def migration(db, monkeypatch):
    spec = importlib.util.spec_from_file_location("migration_0355", BACKEND_ROOT / "alembic/versions/0355_time_marker_single_link.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.op, "execute", lambda sql: db.execute(text(sql)), raising=False)
    return module


def _photo(db, tenant_id: int, taken: datetime) -> StoredFile:
    stored = StoredFile(tenant_id=tenant_id, original_name="a.jpg", mime_type="image/jpeg", storage_path=f"uploads/{uuid.uuid4().hex}.jpg",
                        exif_taken_at=taken.replace(tzinfo=UTC))
    db.add(stored)
    db.flush()
    return stored


def _marker(db, tenant_id: int, title: str, start: datetime, end: datetime, *, all_day: bool = False):
    return markers.create_marker(db, tenant_id, markers.MarkerInput(title, start, end, all_day=all_day), user_id=None)


def _links(db, stored: StoredFile) -> dict[str, str]:
    rows = db.execute(
        text("SELECT m.title, l.state FROM photo_time_marker_link l JOIN time_marker m ON m.id = l.marker_id WHERE l.stored_file_id = :id"),
        {"id": stored.id},
    ).all()
    return {row[0]: row[1] for row in rows}


def _decide(db, stored: StoredFile, marker, state: str) -> None:
    db.execute(
        text(
            "INSERT INTO photo_time_marker_link (tenant_id, stored_file_id, marker_id, state) VALUES (:t, :f, :m, :s) "
            "ON CONFLICT (tenant_id, stored_file_id, marker_id) DO UPDATE SET state = EXCLUDED.state"
        ),
        {"t": stored.tenant_id, "f": stored.id, "m": marker.id, "s": state},
    )


@pytest.mark.owner_setup(reason="Migrationstest: Down-/Upgrade und DDL brauchen die Eigentümerrolle")
def test_existing_links_are_recomputed_to_one_activity(db, migration):
    migration.downgrade()
    tenant, other = make_tenant(db, "A"), make_tenant(db, "B")
    camp = _marker(db, tenant.id, "Hauptlager", datetime(2026, 7, 7), datetime(2026, 7, 21), all_day=True)
    herbs = _marker(db, tenant.id, "Kräuterkunde", datetime(2026, 7, 15, 10), datetime(2026, 7, 15, 12))
    fire = _marker(db, tenant.id, "Lagerfeuer", datetime(2026, 7, 12, 20), datetime(2026, 7, 12, 22))
    evening = _marker(db, tenant.id, "Abschlussabend", datetime(2026, 7, 19, 18), datetime(2026, 7, 19, 23))
    _marker(db, other.id, "Fremdlager", datetime(2026, 7, 7), datetime(2026, 7, 21), all_day=True)
    _marker(db, other.id, "Fremdaktivität", datetime(2026, 7, 15, 10), datetime(2026, 7, 15, 12))

    confirmed_camp = _photo(db, tenant.id, datetime(2026, 7, 15, 11))
    rejected_small = _photo(db, tenant.id, datetime(2026, 7, 15, 11, 15))
    against_time = _photo(db, tenant.id, datetime(2026, 7, 13, 15))
    outside = _photo(db, tenant.id, datetime(2026, 8, 1, 12))
    plain = _photo(db, tenant.id, datetime(2026, 7, 15, 11, 30))
    foreign = _photo(db, other.id, datetime(2026, 7, 15, 11))
    _marker(db, tenant.id, "Gruppe A", datetime(2026, 7, 17, 9), datetime(2026, 7, 17, 11))
    _marker(db, tenant.id, "Gruppe B", datetime(2026, 7, 17, 9), datetime(2026, 7, 17, 11))
    parallel = _photo(db, tenant.id, datetime(2026, 7, 17, 10))
    # alte Regel (0300): alle Treffer
    assert _links(db, plain) == {"Hauptlager": "auto", "Kräuterkunde": "auto"}
    _decide(db, confirmed_camp, camp, "confirmed")
    _decide(db, rejected_small, herbs, "rejected")
    _decide(db, against_time, fire, "confirmed")
    _decide(db, against_time, evening, "confirmed")
    _decide(db, outside, fire, "confirmed")

    migration.upgrade()

    # Bestätigung, die die Zeit ohnehin ergibt: Regel entscheidet (kleinste)
    assert _links(db, confirmed_camp) == {"Kräuterkunde": "auto"}
    # abgelehnt entfällt, die Regel wählt neu (auch die früher abgelehnte, wenn sie die kleinste ist)
    assert _links(db, rejected_small) == {"Kräuterkunde": "auto"}
    # Bestätigungen gegen die Aufnahmezeit: feste Zuordnung zur kleinsten davon
    assert _links(db, against_time) == {"Lagerfeuer": "manual"}
    assert _links(db, outside) == {"Lagerfeuer": "manual"}
    assert _links(db, plain) == {"Kräuterkunde": "auto"}
    # andere Mandanten: ebenso neu, nur mit eigenen Markern
    assert _links(db, foreign) == {"Fremdaktivität": "auto"}
    # parallele Programme: beide gleich kurzen
    assert _links(db, parallel) == {"Gruppe A": "auto", "Gruppe B": "auto"}
    # Schema: höchstens eine feste Zuordnung je Foto, nur auto/manual
    with pytest.raises(Exception):
        with db.begin_nested():
            db.execute(
                text("INSERT INTO photo_time_marker_link (tenant_id, stored_file_id, marker_id, state) VALUES (:t, :f, :m, 'manual')"),
                {"t": tenant.id, "f": outside.id, "m": camp.id},
            )
    with pytest.raises(Exception):
        with db.begin_nested():
            db.execute(text("UPDATE photo_time_marker_link SET state = 'confirmed' WHERE stored_file_id = :f"), {"f": plain.id})


@pytest.mark.owner_setup(reason="Migrationstest: Down-/Upgrade und DDL brauchen die Eigentümerrolle")
def test_downgrade_restores_all_matches(db, migration):
    tenant = make_tenant(db)
    _marker(db, tenant.id, "Hauptlager", datetime(2026, 7, 7), datetime(2026, 7, 21), all_day=True)
    _marker(db, tenant.id, "Kräuterkunde", datetime(2026, 7, 15, 10), datetime(2026, 7, 15, 12))
    photo = _photo(db, tenant.id, datetime(2026, 7, 15, 11))
    assert _links(db, photo) == {"Kräuterkunde": "auto"}
    migration.downgrade()
    assert _links(db, photo) == {"Hauptlager": "auto", "Kräuterkunde": "auto"}
    migration.upgrade()
    assert _links(db, photo) == {"Kräuterkunde": "auto"}
