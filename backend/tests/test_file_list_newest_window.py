"""Dateiliste «Neueste zuerst» über ein Fenster der neuesten Dateien (1.17, TTFB Startseite).

``StoredFileRepository.list_tenant_files`` rechnet eine Seite mit ``sort_by=created_at desc`` zuerst
nur über die neuesten Dateien des Mandanten (zusätzliche Bedingung ``created_at >= Schwelle``) und
fällt auf die volle Abfrage zurück, wenn das Fenster die Seite nicht füllt. Äquivalenztest: für jede
Klassifizierungsstufe, Protokoll-/Lesekreis-/Auftragsregel, fremde Mandanten und geteilte Alben
liefert das Fenster genau dieselbe Seite (gleiche Dateien, gleiche Reihenfolge) wie die Abfrage ohne
Fenster - die Sichtbarkeit ändert sich nicht, nur die Menge, über die sie ausgewertet wird.
"""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.api.routes import files as file_routes
from app.models import Event, GalleryImage, ProtocolImage, StoredFile
from app.models.entities import (
    Circle, CircleMember, PhotoAlbum, PhotoAlbumItem, PhotoAlbumTenantShare, SubmissionUpload, SubmissionUploadFile,
)
from app.repositories import file_repository
from app.repositories.file_repository import StoredFileRepository
from app.services import dashboard_service
from tests.document_support import submission_document
from tests.factories import (
    make_app_user, make_current_user, make_protocol, make_protocol_element, make_protocol_element_block, make_template,
    make_tenant,
)

PAGES = [(0, 1), (0, 6), (2, 6), (0, 20), (7, 13), (0, 60)]


def _file(db, tenant_id: int, name: str, created_at: datetime, *, level: int = 1, mime: str = "image/jpeg") -> StoredFile:
    stored = StoredFile(
        tenant_id=tenant_id, original_name=name, mime_type=mime, storage_path=f"t/{tenant_id}/{uuid.uuid4().hex}",
        file_size_bytes=1, classification=level, created_at=created_at,
    )
    db.add(stored)
    db.flush()
    return stored


def _world(db):
    """Mandant A mit Dateien aller Herkünfte und Stufen, fremder Mandant B mit NEUEREN Dateien
    (stünden sie in A's Liste, lägen sie oben) und geteilten Alben in beide Richtungen."""
    tenant, other = make_tenant(db, "A"), make_tenant(db, "B")
    admin_row = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id, role_code="admin")
    writer_row = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id, role_code="writer")
    reader_row = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id, role_code="reader")
    base = datetime.now(UTC) - timedelta(days=30)
    clock = iter(range(10_000))

    def at() -> datetime:
        # gemischte Reihenfolge der Herkünfte, je Datei eigene Zeit; einige Zeiten doppelt (Gleichstand -> id)
        step = next(clock)
        return base + timedelta(minutes=step - (step % 5 == 4))

    # Lesekreis mit Leser/Schreiber nur als Mitglied des einen Kreises
    member_circle = Circle(tenant_id=tenant.id, name="Vorstand")
    foreign_circle = Circle(tenant_id=tenant.id, name="Andere")
    db.add_all([member_circle, foreign_circle])
    db.flush()
    db.add_all([
        CircleMember(tenant_id=tenant.id, circle_id=member_circle.id, kind="user", user_id=writer_row.id),
        CircleMember(tenant_id=tenant.id, circle_id=member_circle.id, kind="user", user_id=reader_row.id),
    ])
    template = make_template(db, tenant.id)
    events = []
    for level in (0, 1, 2):
        event = Event(tenant_id=tenant.id, title=f"Termin {level}", event_date=base.date(), event_category_id=1, classification=level)
        db.add(event)
        events.append(event)
    db.flush()
    rounds = 0
    for status in ("geplant", "durchgeführt", "abgeschlossen"):
        for level in (0, 1, 2):
            for circle in (None, member_circle, foreign_circle):
                protocol = make_protocol(db, tenant.id, template.id, protocol_number=f"P-{status}-{level}-{rounds}", status=status)
                rounds += 1
                protocol.classification = level
                protocol.reading_circle_id = circle.id if circle is not None else None
                block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {})
                for sort_index, file_level in enumerate((0, 1, 2)):
                    stored = _file(db, tenant.id, f"protokoll-{protocol.protocol_number}-{file_level}.jpg", at(), level=file_level)
                    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=stored.id, sort_index=sort_index))
                    # Ein Teil der Protokollbilder steht zusätzlich in der Galerie
                    if sort_index == 1:
                        db.add(GalleryImage(tenant_id=tenant.id, stored_file_id=stored.id))
    for i in range(60):
        stored = _file(db, tenant.id, f"galerie-{i}.jpg" if i % 4 else f"dokument-{i}.pdf", at(), level=i % 3,
                       mime="image/jpeg" if i % 4 else "application/pdf")
        db.add(GalleryImage(tenant_id=tenant.id, stored_file_id=stored.id, event_id=events[i % 3].id if i % 2 else None))
    for level in (0, 1, 2):
        assignment, _upload, _stored = submission_document(db, tenant.id, f"abgabe-{level}.pdf", b"%PDF-1.4 test")
        assignment.classification = level
        for k in range(4):
            stored = _file(db, tenant.id, f"abgabe-{level}-{k}.pdf", at(), level=k % 3, mime="application/pdf")
            upload = SubmissionUpload(assignment_id=assignment.id, list_entry_id=_upload.list_entry_id, status="submitted")
            db.add(upload)
            db.flush()
            db.add(SubmissionUploadFile(upload_id=upload.id, stored_file_id=stored.id))
            # Abgabe-Datei zusätzlich in der Galerie (eigener Auftrag gilt trotzdem)
            if k == 1:
                db.add(GalleryImage(tenant_id=tenant.id, stored_file_id=stored.id, submission_assignment_id=assignment.id))
    # Fremder Mandant: neueste Dateien überhaupt; Album von B an A geteilt und umgekehrt
    foreign_ids = []
    for i in range(40):
        stored = _file(db, other.id, f"fremd-{i}.jpg", base + timedelta(days=10, minutes=i), level=i % 3)
        db.add(GalleryImage(tenant_id=other.id, stored_file_id=stored.id))
        foreign_ids.append(stored)
    shared_in = PhotoAlbum(tenant_id=other.id, name="Von B", kind="manual")
    own_album = PhotoAlbum(tenant_id=tenant.id, name="Von A", kind="manual")
    db.add_all([shared_in, own_album])
    db.flush()
    for stored in foreign_ids[:15]:
        db.add(PhotoAlbumItem(album_id=shared_in.id, file_id=stored.public_id))
    db.add(PhotoAlbumTenantShare(album_id=shared_in.id, tenant_id=tenant.id, status="accepted"))
    db.add(PhotoAlbumTenantShare(album_id=own_album.id, tenant_id=other.id, status="accepted"))
    db.flush()

    def user(row, role, **changes):
        current = make_current_user(tenant.id, role=role, user_id=row.id)
        return dataclasses.replace(current, **changes) if changes else current

    users = {
        "admin": user(admin_row, "admin"),
        "admin_ohne_mfa": user(admin_row, "admin", mfa_verified=False),
        "writer": user(writer_row, "writer"),
        # Leser mit Ablage und Fotos, ohne Entwürfe: nur abgeschlossene Protokolle, Lesekreise zählen
        "reader": user(reader_row, "reader", permissions=frozenset({"meetings.read", "files.read", "photos.read"})),
        "nur_fotos": user(reader_row, "reader", permissions=frozenset({"photos.read", "meetings.read"})),
    }
    return tenant, other, users, {stored.public_id for stored in foreign_ids}


def _page(db, user, skip: int, limit: int) -> list[uuid.UUID]:
    rows = dashboard_service._call(file_routes.list_files, skip=skip, limit=limit, sort_by="created_at", sort_dir="desc", db=db, user=user)
    return [row.id for row in rows]


def test_newest_window_returns_exactly_the_same_pages(db, monkeypatch):
    _tenant, _other, users, foreign = _world(db)
    real_cutoff = StoredFileRepository._newest_cutoff
    used = {"window": 0, "fallback": 0}

    for name, user in users.items():
        for skip, limit in PAGES:
            # Ohne Fenster (Verhalten vor 1.17)
            monkeypatch.setattr(StoredFileRepository, "_newest_cutoff", staticmethod(lambda *_args, **_kwargs: None))
            expected = _page(db, user, skip, limit)
            assert not set(expected) & foreign, f"{name}: fremde Datei in der eigenen Liste"
            # Mit Fenster, möglichst eng (genau skip+limit neueste Dateien) und etwas weiter
            for window_min, factor in ((1, 1), (1, 2), (25, 1)):
                monkeypatch.setattr(StoredFileRepository, "_newest_cutoff", real_cutoff)
                monkeypatch.setattr(file_repository, "NEWEST_WINDOW_MIN", window_min)
                monkeypatch.setattr(file_repository, "NEWEST_WINDOW_FACTOR", factor)
                calls = []
                original = StoredFileRepository._newest_cutoff

                def spy(db_, tenant_id, needed, _original=original, _calls=calls):
                    value = _original(db_, tenant_id, needed)
                    _calls.append(value)
                    return value

                monkeypatch.setattr(StoredFileRepository, "_newest_cutoff", staticmethod(spy))
                actual = _page(db, user, skip, limit)
                assert actual == expected, f"{name} skip={skip} limit={limit} Fenster={window_min}/{factor}"
                assert calls and calls[0] is not None
                # Fenster voll -> Seite aus dem Fenster; sonst Rückfall auf die volle Abfrage
                used["window" if len(expected) == limit else "fallback"] += 1
            monkeypatch.setattr(file_repository, "NEWEST_WINDOW_MIN", 500)
            monkeypatch.setattr(file_repository, "NEWEST_WINDOW_FACTOR", 8)
    # Beide Wege kamen vor (sonst prüft der Test nur einen)
    assert used["window"] and used["fallback"], used


def test_window_is_not_used_for_albums_or_other_sort_orders(db, monkeypatch):
    _tenant, _other, users, _foreign = _world(db)
    calls = []
    monkeypatch.setattr(StoredFileRepository, "_newest_cutoff", staticmethod(lambda *args: calls.append(args)))
    user = users["admin"]
    dashboard_service._call(file_routes.list_files, skip=0, limit=6, sort_by="created_at", sort_dir="asc", db=db, user=user)
    dashboard_service._call(file_routes.list_files, skip=0, limit=6, sort_by="original_name", sort_dir="desc", db=db, user=user)
    dashboard_service._call(file_routes.list_files, skip=0, limit=6, sort_by="group_date", sort_dir="desc", db=db, user=user)
    assert calls == []


@pytest.mark.parametrize("role", ["admin", "writer", "reader"])
def test_dashboard_files_widget_matches_the_full_list(db, monkeypatch, role):
    """Das Widget «Dateien» der Übersicht zeigt dieselben sechs Dateien wie die Liste ohne Fenster."""
    _tenant, _other, users, _foreign = _world(db)
    user = users[role]
    monkeypatch.setattr(file_repository, "NEWEST_WINDOW_MIN", 1)
    monkeypatch.setattr(file_repository, "NEWEST_WINDOW_FACTOR", 1)
    with_window = dashboard_service._files(db, user)
    monkeypatch.setattr(StoredFileRepository, "_newest_cutoff", staticmethod(lambda *_args, **_kwargs: None))
    without_window = dashboard_service._files(db, user)
    assert with_window == without_window
