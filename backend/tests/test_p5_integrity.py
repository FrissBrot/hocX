"""Datenmodell-Härtung P5 (1.15, Migration 1050_p5_integrity_versions).

- Album-Einträge zeigen nur auf vorhandene Dateien (Trigger wie ein Fremdschlüssel, F-380):
  Einfügen/Umhängen auf eine fehlende Datei scheitert, Löschen der Datei entfernt die Einträge.
- Höchstens ein empfohlener Plan (F-312), auch an upsert_plan vorbei.
- Hilfsfunktionen und Abgabebox-Policy ohne Auskunft über fremde Organisationen (F-39).
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.models.entities import PhotoAlbum, PhotoAlbumItem, StoredFile, SubmissionAssignment, SubmissionUpload, SubmissionUploadFile
from app.schemas.submission import SubmissionLinkCreate
from app.services.submission_link_service import SubmissionLinkService
from tests.factories import make_event, make_tenant


def _file(db, tenant_id: int, path: str | None = None) -> StoredFile:
    stored = StoredFile(tenant_id=tenant_id, original_name="f.jpg", mime_type="image/jpeg",
                        storage_path=path or f"uploads/{uuid.uuid4().hex}", scan_status="clean")
    db.add(stored)
    db.flush()
    return stored


def _album(db, tenant_id: int) -> PhotoAlbum:
    album = PhotoAlbum(tenant_id=tenant_id, name=f"Album {uuid.uuid4().hex[:6]}")
    db.add(album)
    db.flush()
    return album


def _items(db, album_id) -> set:
    return set(db.scalars(text("SELECT file_id FROM photo_album_item WHERE album_id = :a"), {"a": album_id}))


def test_album_item_needs_an_existing_file(db):
    tenant = make_tenant(db)
    album = _album(db, tenant.id)
    db.execute(text("SAVEPOINT p5_item"))
    with pytest.raises(IntegrityError) as missing:
        db.execute(text("INSERT INTO photo_album_item (album_id, file_id) VALUES (:a, :f)"), {"a": album.id, "f": uuid.uuid4()})
    assert missing.value.orig.diag.constraint_name == "fk_photo_album_item_file"
    db.execute(text("ROLLBACK TO SAVEPOINT p5_item"))

    photo = _file(db, tenant.id)
    db.add(PhotoAlbumItem(album_id=album.id, file_id=photo.public_id))
    db.flush()
    # Umhängen auf eine fehlende Datei scheitert ebenso
    db.execute(text("SAVEPOINT p5_item"))
    with pytest.raises(IntegrityError):
        db.execute(text("UPDATE photo_album_item SET file_id = :f WHERE album_id = :a"), {"a": album.id, "f": uuid.uuid4()})
    db.execute(text("ROLLBACK TO SAVEPOINT p5_item"))
    assert _items(db, album.id) == {photo.public_id}


def test_deleting_a_file_removes_its_album_items(db):
    tenant = make_tenant(db)
    album, other_album = _album(db, tenant.id), _album(db, tenant.id)
    photo, keep = _file(db, tenant.id), _file(db, tenant.id)
    assignment = SubmissionAssignment(tenant_id=tenant.id, title="Abgabe", public_slug=f"a-{uuid.uuid4().hex[:8]}", source_type="manual")
    db.add(assignment)
    db.flush()
    upload = SubmissionUpload(assignment_id=assignment.id, status="submitted")
    db.add(upload)
    db.flush()
    submitted = SubmissionUploadFile(upload_id=upload.id, stored_file_id=_file(db, tenant.id).id, sort_index=0)
    db.add(submitted)
    db.flush()
    db.add_all([
        PhotoAlbumItem(album_id=album.id, file_id=photo.public_id),
        PhotoAlbumItem(album_id=other_album.id, file_id=photo.public_id),
        PhotoAlbumItem(album_id=album.id, file_id=keep.public_id),
        PhotoAlbumItem(album_id=album.id, file_id=submitted.public_id),
    ])
    db.flush()

    db.execute(delete(StoredFile).where(StoredFile.id == photo.id))
    db.execute(delete(SubmissionUploadFile).where(SubmissionUploadFile.id == submitted.id))
    db.expire_all()
    assert _items(db, album.id) == {keep.public_id}
    assert _items(db, other_album.id) == set()


def test_only_one_featured_plan_in_the_database(db):
    db.execute(text("UPDATE plan SET is_featured = false WHERE is_featured"))
    db.execute(text("INSERT INTO plan (code, name, is_featured) VALUES ('p5_feat_a', 'A', true)"))
    db.execute(text("SAVEPOINT p5_plan"))
    with pytest.raises(IntegrityError) as second:
        db.execute(text("INSERT INTO plan (code, name, is_featured) VALUES ('p5_feat_b', 'B', true)"))
    assert "ex_plan_single_featured" in str(second.value.orig)
    db.execute(text("ROLLBACK TO SAVEPOINT p5_plan"))
    # Nicht empfohlene Pläne sind beliebig viele möglich
    db.execute(text("INSERT INTO plan (code, name) VALUES ('p5_plain_a', 'A2'), ('p5_plain_b', 'B2')"))


def test_upsert_plan_moves_the_featured_mark_within_one_transaction(db):
    from app.schemas.admin import AdminPlanWrite
    from app.services.admin_tenant_service import AdminTenantService

    service = AdminTenantService()
    service.upsert_plan(db, "p5_up_a", AdminPlanWrite(name="Up A", is_featured=True))
    service.upsert_plan(db, "p5_up_b", AdminPlanWrite(name="Up B", is_featured=True))
    # Die zurückgestellte Prüfung jetzt auslösen (in Tests ist commit nur ein Savepoint)
    db.execute(text("SET CONSTRAINTS ex_plan_single_featured IMMEDIATE"))
    assert list(db.scalars(text("SELECT code FROM plan WHERE is_featured"))) == ["p5_up_b"]


# ── Abgabebox / Hilfsfunktionen (F-39) ──────────────────────────────────────────────────


def _as_role(db, role: str, sql: str, params: dict | None = None, *, link_token: str = "", tenant_id: int | None = None):
    """(rows, None) oder (None, Fehlertext); SAVEPOINT-Rollback setzt Autorisierung und Fehlerzustand zurück."""
    connection = db.connection()
    connection.execute(text("SAVEPOINT p5_role_probe"))
    try:
        connection.execute(text(f"SET LOCAL SESSION AUTHORIZATION {role}"))  # sql-ok: feste Rollennamen im Test
        connection.execute(text("SELECT set_config('app.abgabebox_link', :token, true)"), {"token": link_token})
        connection.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id) if tenant_id else ""})
        result = connection.execute(text(sql), params or {})
        return (result.all() if result.returns_rows else []), None
    except DBAPIError as exc:
        return None, str(exc.orig)
    finally:
        connection.execute(text("ROLLBACK TO SAVEPOINT p5_role_probe"))


_OWNER = pytest.mark.owner_setup(reason="wechselt per SESSION AUTHORIZATION auf eine Laufzeitrolle (nur als Eigentümerin möglich)")


@_OWNER
def test_upload_path_referenced_answers_only_quarantine_paths_for_the_abgabebox(db):
    tenant = make_tenant(db)
    _file(db, tenant.id, path="quarantine/tenant-x/a.pdf")
    _file(db, tenant.id, path="uploads/p5/b.pdf")
    sql = "SELECT public.upload_path_referenced(:p)"
    assert _as_role(db, "hocx_abgabebox", sql, {"p": "quarantine/tenant-x/a.pdf"}) == ([(True,)], None)
    assert _as_role(db, "hocx_abgabebox", sql, {"p": "uploads/p5/b.pdf"}) == ([(False,)], None)
    rows, error = _as_role(db, "hocx_app", sql, {"p": "quarantine/tenant-x/a.pdf"}, tenant_id=tenant.id)
    assert rows is None and "permission denied" in error


@_OWNER
def test_album_owner_is_only_revealed_for_the_own_organisation(db):
    tenant, other = make_tenant(db), make_tenant(db, "Fremd")
    album = _album(db, other.id)
    sql = "SELECT public.hocx_rls_album_owner(:a)"
    assert _as_role(db, "hocx_app", sql, {"a": album.id}, tenant_id=other.id) == ([(other.id,)], None)
    assert _as_role(db, "hocx_app", sql, {"a": album.id}, tenant_id=tenant.id) == ([(None,)], None)
    rows, error = _as_role(db, "hocx_abgabebox", sql, {"a": album.id})
    assert rows is None and "permission denied" in error


@_OWNER
def test_abgabebox_upload_only_for_events_of_the_link_organisation(db):
    tenant, other = make_tenant(db), make_tenant(db, "Fremd")
    link = SubmissionLinkService().create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=tenant.id)
    assignment = SubmissionAssignment(tenant_id=tenant.id, title="Abgabe", public_slug=f"a-{uuid.uuid4().hex[:8]}", source_type="manual")
    db.add(assignment)
    db.flush()
    own_event, foreign_event = make_event(db, tenant.id), make_event(db, other.id)
    sql = "INSERT INTO submission_upload (assignment_id, status, event_id) VALUES (:a, 'submitted', :e)"
    assert _as_role(db, "hocx_abgabebox", sql, {"a": assignment.id, "e": own_event.id}, link_token=link.token) == ([], None)
    rows, error = _as_role(db, "hocx_abgabebox", sql, {"a": assignment.id, "e": foreign_event.id}, link_token=link.token)
    assert rows is None and "row-level security" in error
