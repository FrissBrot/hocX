"""Veröffentlichung folgt dem Zusammenhang (hocX 1.17, K9-O1).

- Trigger (Migration 1430): steigt ein Bild, eine Datei, ein Album, ein Auftrag, ein Export oder ein
  Protokoll, zieht die Datenbank abhängige Veröffentlichungen sofort zurück, mit Audit.
- Mitveröffentlichen: ein Protokoll veröffentlicht seine Bilder im selben Schritt.
- Job ``publication_consistency``: prüft alle Veröffentlichungen, zieht zurück und meldet einmal.
"""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, date, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import classification as classification_routes
from app.models import InboxItem, Protocol
from app.models.entities import DocumentExport, PhotoAlbum, PhotoAlbumItem, ProtocolImage, StoredFile
from app.schemas.classification import PublicationRequest
from app.services import publication
from app.services.content_access import Clearance, public_stored_file_clause
from tests.factories import (
    make_app_user,
    make_current_user,
    make_fine,
    make_finance_account,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)
from tests.test_share_link_routes import _isolated_storage_root, _make_file  # noqa: F401 - Fixture

PUBLIC, INTERNAL, CONFIDENTIAL = 0, 1, 2


@pytest.fixture(autouse=True)
def _no_pdf(monkeypatch):
    from app.services import document_render_jobs

    monkeypatch.setattr(document_render_jobs, "enqueue_protocol_pdf", lambda db, protocol, after_change=False: None)


def _writer(db, tenant_id: int):
    account = make_app_user(db, f"k9o1-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant_id, role_code="admin")
    return dataclasses.replace(make_current_user(tenant_id, "writer", user_id=account.id), mfa_verified=True)


def _audit(db, action: str, entity_id: int | None = None) -> list[dict]:
    sql = "SELECT details_json FROM audit_log WHERE action = :a" + (" AND entity_id = :id" if entity_id is not None else "") + " ORDER BY id"
    return [row.details_json for row in db.execute(text(sql), {"a": action, "id": entity_id})]


def _protocol_with_image(db, name: str, *, status: str = "abgeschlossen"):
    tenant = make_tenant(db, name)
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id, protocol_number="K-1", protocol_date=date(2026, 3, 1), status=status)
    protocol.title = "Sitzung"
    image = _make_file(db, tenant.id, f"{uuid.uuid4().hex[:6]}.png")
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}, element_type_code="image")
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=image.id))
    db.flush()
    return tenant, protocol, image, block


def _published(db, model, obj_id) -> bool:
    return db.scalar(select(model.published_at).where(model.id == obj_id)) is not None


# ── Mitveröffentlichen (löst das Henne-Ei-Problem) ───────────────────────────────


def test_publishing_a_closed_protocol_publishes_its_images(db, _isolated_storage_root):
    tenant, protocol, image, _ = _protocol_with_image(db, "Mit Bild K9O1")
    assert int(image.classification) == INTERNAL
    writer = _writer(db, tenant.id)
    result = classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Jahresbericht"), db=db, user=writer)
    assert result.published
    db.refresh(image)
    assert image.classification == PUBLIC and image.published_by == writer.user_id
    assert image.id in set(db.scalars(select(StoredFile.id).where(public_stored_file_clause(tenant.id))))
    [entry] = _audit(db, "file.published", image.id)
    assert entry["with_protocol"] == str(protocol.public_id) and entry["reason"] == "Jahresbericht"


def test_confidential_image_still_blocks_and_nothing_changes(db, _isolated_storage_root):
    tenant, protocol, image, block = _protocol_with_image(db, "Vertraulich K9O1")
    free = _make_file(db, tenant.id, "frei.png")
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=free.id, sort_index=1))
    image.classification = CONFIDENTIAL
    db.flush()
    with pytest.raises(HTTPException) as blocked:
        classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Website"), db=db, user=_writer(db, tenant.id))
    assert blocked.value.detail["code"] == "publication_blocked_by_content"
    assert not _published(db, Protocol, protocol.id) and not _published(db, StoredFile, free.id)


def test_image_with_another_non_public_context_blocks_everything(db, _isolated_storage_root):
    """Bild steht zusätzlich in einem internen Protokoll: 409, Protokoll und Bild unverändert."""
    tenant, protocol, image, _ = _protocol_with_image(db, "Zweitprotokoll K9O1")
    other = make_protocol(db, tenant.id, protocol.template_id, protocol_number="K-2", protocol_date=date(2026, 4, 1))
    block = make_protocol_element_block(db, make_protocol_element(db, other.id).id, {}, element_type_code="image")
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=image.id))
    db.flush()
    with pytest.raises(HTTPException) as context:
        classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Website"), db=db, user=_writer(db, tenant.id))
    assert context.value.detail["code"] == "publication_follows_context"
    db.expire_all()
    assert not _published(db, Protocol, protocol.id)
    assert db.scalar(select(Protocol.classification).where(Protocol.id == protocol.id)) == INTERNAL
    assert db.scalar(select(StoredFile.classification).where(StoredFile.id == image.id)) == INTERNAL
    assert _audit(db, "protocol.published", protocol.id) == []


# ── Trigger je Zusammenhang ──────────────────────────────────────────────────────


def _publish_with_image(db, name: str):
    tenant, protocol, image, block = _protocol_with_image(db, name)
    writer = _writer(db, tenant.id)
    classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Website"), db=db, user=writer)
    db.refresh(protocol)
    db.refresh(image)
    assert protocol.published_at is not None and image.published_at is not None
    return tenant, protocol, image, block, writer


def test_raising_an_image_withdraws_its_closed_protocol(db, _isolated_storage_root):
    tenant, protocol, image, _, _ = _publish_with_image(db, "Bild hoch K9O1")
    db.execute(text("UPDATE stored_file SET classification = 1 WHERE id = :id"), {"id": image.id})
    db.expire_all()
    assert not _published(db, Protocol, protocol.id) and not _published(db, StoredFile, image.id)
    [entry] = _audit(db, "protocol.unpublished", protocol.id)
    assert entry == {"reason": "image_level", "automatic": True, "trigger": True, "ref": str(protocol.public_id)}
    assert not Clearance.public(tenant.id).can_see_object(db.get(Protocol, protocol.id))


def test_trigger_works_under_the_app_role_with_rls(db, _isolated_storage_root):
    """Laufzeitrolle hocx_app im Mandanten: der Trigger (SECURITY DEFINER) zieht trotzdem zurück
    und schreibt das Audit."""
    from app.core.tenant_scope import bind_tenant_scope

    tenant, protocol, image, _, _ = _publish_with_image(db, "Rolle K9O1")
    db.execute(text("SET LOCAL ROLE hocx_app"))
    bind_tenant_scope(db, tenant.id)
    try:
        db.execute(text("UPDATE stored_file SET classification = 1 WHERE id = :id"), {"id": image.id})
    finally:
        bind_tenant_scope(db, None)
        db.execute(text("RESET ROLE"))
    db.expire_all()
    assert not _published(db, Protocol, protocol.id)
    assert len(_audit(db, "protocol.unpublished", protocol.id)) == 1


def test_raising_an_image_leaves_open_protocols_to_the_status_change(db, _isolated_storage_root):
    tenant, protocol, image, _ = _protocol_with_image(db, "Offen K9O1", status="vorbereitet")
    classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Website"), db=db, user=_writer(db, tenant.id))
    db.execute(text("UPDATE stored_file SET classification_min = 1 WHERE id = :id"), {"id": image.id})
    db.expire_all()
    assert _published(db, Protocol, protocol.id)
    assert _audit(db, "protocol.unpublished", protocol.id) == []


def test_adding_a_non_public_image_withdraws_the_closed_protocol(db, _isolated_storage_root):
    tenant, protocol, _, block, _ = _publish_with_image(db, "Bild dazu K9O1")
    internal = _make_file(db, tenant.id, "intern.png")
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=internal.id, sort_index=1))
    db.flush()
    db.expire_all()
    assert not _published(db, Protocol, protocol.id)


def test_raising_a_protocol_withdraws_its_files_and_lowering_never_republishes(db, _isolated_storage_root):
    tenant, protocol, image, _, _ = _publish_with_image(db, "Protokoll hoch K9O1")
    export_file = _make_file(db, tenant.id, "protokoll.pdf")
    export_file.classification = PUBLIC
    export_file.published_at = datetime.now(UTC)
    db.flush()
    db.add(DocumentExport(tenant_id=tenant.id, document_type="protocol", protocol_id=protocol.id, stored_file_id=export_file.id, classification=PUBLIC))
    db.flush()
    db.execute(text("UPDATE protocol SET classification_min = 2 WHERE id = :id"), {"id": protocol.id})
    db.expire_all()
    assert not _published(db, StoredFile, image.id) and not _published(db, StoredFile, export_file.id)
    contexts = {entry["context"] for entry in _audit(db, "file.unpublished")}
    assert contexts == {"protocol"}
    db.execute(text("UPDATE protocol SET classification_min = 0 WHERE id = :id"), {"id": protocol.id})
    db.expire_all()
    assert not _published(db, StoredFile, image.id)


def test_raising_an_assignment_withdraws_its_files_and_album(db, _isolated_storage_root):
    from app.models import SubmissionAssignment, SubmissionUpload, SubmissionUploadFile

    tenant = make_tenant(db, "Auftrag K9O1")
    assignment = SubmissionAssignment(tenant_id=tenant.id, title="Fotos", public_slug=f"k9o1-{uuid.uuid4().hex[:6]}",
                                      source_type="manual", owner_access="off", classification=PUBLIC)
    db.add(assignment)
    db.flush()
    upload = SubmissionUpload(assignment_id=assignment.id, status="submitted")
    db.add(upload)
    stored = _make_file(db, tenant.id, "abgabe.png")
    stored.classification = PUBLIC
    stored.published_at = datetime.now(UTC)
    album = PhotoAlbum(tenant_id=tenant.id, name="Abgabe", kind="submission", submission_assignment_id=assignment.id,
                       classification=PUBLIC, published_at=datetime.now(UTC))
    db.add(album)
    db.flush()
    db.add(SubmissionUploadFile(upload_id=upload.id, stored_file_id=stored.id))
    db.flush()
    db.execute(text("UPDATE submission_assignment SET classification = 1 WHERE id = :id"), {"id": assignment.id})
    db.expire_all()
    assert not _published(db, StoredFile, stored.id) and not _published(db, PhotoAlbum, album.id)
    assert [e["context"] for e in _audit(db, "album.unpublished")] == ["submission_assignment"]


def test_raising_an_export_withdraws_its_file(db, _isolated_storage_root):
    tenant = make_tenant(db, "Export K9O1")
    stored = _make_file(db, tenant.id, "export.pdf")
    stored.classification = PUBLIC
    stored.published_at = datetime.now(UTC)
    db.flush()
    export = DocumentExport(tenant_id=tenant.id, document_type="list", stored_file_id=stored.id, classification=PUBLIC)
    db.add(export)
    db.flush()
    db.execute(text("UPDATE document_export SET classification = 1 WHERE id = :id"), {"id": export.id})
    db.expire_all()
    assert not _published(db, StoredFile, stored.id)


def test_raising_an_album_above_internal_withdraws_its_photos(db, _isolated_storage_root):
    tenant = make_tenant(db, "Album K9O1")
    photo = _make_file(db, tenant.id, "album.png")
    photo.classification = PUBLIC
    photo.published_at = datetime.now(UTC)
    album = PhotoAlbum(tenant_id=tenant.id, name="Lager", classification=PUBLIC)
    db.add(album)
    db.flush()
    db.add(PhotoAlbumItem(album_id=album.id, file_id=photo.public_id))
    db.flush()
    # «intern» ist die Vorgabe automatischer Alben: kein Zusammenhang, der verbirgt
    db.execute(text("UPDATE photo_album SET classification = 1 WHERE id = :id"), {"id": album.id})
    db.expire_all()
    assert _published(db, StoredFile, photo.id)
    db.execute(text("UPDATE photo_album SET classification = 2 WHERE id = :id"), {"id": album.id})
    db.expire_all()
    assert not _published(db, StoredFile, photo.id)
    assert photo.id not in set(db.scalars(select(StoredFile.id).where(public_stored_file_clause(tenant.id))))
    # Ein weiteres veröffentlichtes Bild kommt in das vertrauliche Album: sofort zurückgezogen
    later = _make_file(db, tenant.id, "spaeter.png")
    later.classification = PUBLIC
    later.published_at = datetime.now(UTC)
    db.flush()
    db.add(PhotoAlbumItem(album_id=album.id, file_id=later.public_id))
    db.flush()
    db.expire_all()
    assert not _published(db, StoredFile, later.id)
    # Erneut veröffentlichen geht nicht, solange das Album darüber liegt
    with pytest.raises(HTTPException) as context:
        publication.publish(db, _writer(db, tenant.id), "file", [db.get(StoredFile, photo.id)], reason=None)
    assert context.value.detail["code"] == "publication_follows_context"


def test_trigger_stays_in_the_tenant(db, _isolated_storage_root):
    """Ein Protokoll eines anderen Mandanten, das (unzulässig) dasselbe Bild nennt, bleibt unberührt."""
    tenant, protocol, image, _, _ = _publish_with_image(db, "Mandant K9O1")
    other_tenant, other, _, other_block, _ = _publish_with_image(db, "Fremd K9O1")
    db.add(ProtocolImage(protocol_element_block_id=other_block.id, stored_file_id=image.id, sort_index=5))
    db.flush()
    db.expire_all()
    # Fremdes Bild im fremden Protokoll: der Trigger ignoriert die Verknüpfung über Mandanten
    assert _published(db, Protocol, other.id)
    db.execute(text("UPDATE stored_file SET classification = 1 WHERE id = :id"), {"id": image.id})
    db.expire_all()
    assert not _published(db, Protocol, protocol.id)
    assert _published(db, Protocol, other.id)


# ── Nächtliche Prüfung ───────────────────────────────────────────────────────────


def _notices(db, user_id: int, kind: str) -> list[InboxItem]:
    return list(db.scalars(select(InboxItem).where(InboxItem.user_id == user_id, InboxItem.kind == kind)))


def _run_job(db, monkeypatch):
    # Der Job committet je Mandant; im Test bleibt alles in der Test-Transaktion
    monkeypatch.setattr(db, "commit", db.flush)
    return publication.run_consistency_job(db)


def test_job_withdraws_protocol_with_fines_after_closing_and_notifies_once(db, monkeypatch, _isolated_storage_root):
    tenant, protocol, _, _, writer = _publish_with_image(db, "Bussen K9O1")
    tenant.fines_enabled = True
    db.flush()
    # Busse entsteht nach dem Abschluss (kein Stufenwechsel - der Trigger sieht sie nicht)
    make_fine(db, protocol.id, make_finance_account(db, tenant.id).id)
    db.expire_all()
    assert _published(db, Protocol, protocol.id)
    stats = _run_job(db, monkeypatch)
    assert stats["protocols"] >= 1 and stats["failed"] == 0
    assert not _published(db, Protocol, protocol.id)
    [entry] = _audit(db, "protocol.unpublished", protocol.id)
    assert entry["reason"] == "content_min_level" and entry["automatic"] is True
    # Hinweis an die Person, die veröffentlicht hat: Inhalt vertraulich -> ohne Titel (K7)
    [notice] = _notices(db, writer.user_id, "protocol.unpublished")
    assert notice.title == "" and notice.event_count == 1
    # Zweiter Lauf: nichts mehr veröffentlicht, kein zweiter Hinweis
    _run_job(db, monkeypatch)
    assert len(_audit(db, "protocol.unpublished", protocol.id)) == 1
    [again] = _notices(db, writer.user_id, "protocol.unpublished")
    assert again.event_count == 1


def test_job_withdraws_files_whose_context_is_not_public(db, monkeypatch, _isolated_storage_root):
    """Bestand/Direktzugriff: Datei veröffentlicht, Zusammenhang intern (kein Trigger-Ereignis)."""
    tenant = make_tenant(db, "Datei Job K9O1")
    writer = _writer(db, tenant.id)
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    clean = _make_file(db, tenant.id, "frei.png")
    stale = _make_file(db, tenant.id, "alt.png")
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}, element_type_code="image")
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=stale.id))
    db.flush()
    # Direkt geschrieben (Bestand, Wartung): der Trigger feuert nur bei Stufe/Verknüpfung
    db.execute(text("UPDATE stored_file SET classification = 0, published_at = now(), published_by = :u WHERE id IN (:a, :b)"),
               {"u": writer.user_id, "a": clean.id, "b": stale.id})
    db.expire_all()
    stats = _run_job(db, monkeypatch)
    assert stats["files"] == 1
    assert _published(db, StoredFile, clean.id) and not _published(db, StoredFile, stale.id)
    [entry] = _audit(db, "file.unpublished", stale.id)
    assert entry["reason"] == "context_level" and entry["automatic"] is True
    [notice] = _notices(db, writer.user_id, "publication.withdrawn")
    assert notice.title == "" and notice.subject_type == "publication"
    _run_job(db, monkeypatch)
    assert len(_notices(db, writer.user_id, "publication.withdrawn")) == 1
    assert len(_audit(db, "file.unpublished", stale.id)) == 1


def test_job_leaves_clean_publications_alone(db, monkeypatch, _isolated_storage_root):
    tenant, protocol, image, _, writer = _publish_with_image(db, "Sauber K9O1")
    stats = _run_job(db, monkeypatch)
    assert _published(db, Protocol, protocol.id) and _published(db, StoredFile, image.id)
    assert _notices(db, writer.user_id, "protocol.unpublished") == []
    assert stats["failed"] == 0


def test_job_is_registered_with_its_own_lock():
    from app.core.job_registry import JOB_DEFINITIONS
    from app.core.lock_ids import BACKGROUND_LOCK_IDS

    assert "publication_consistency" in BACKGROUND_LOCK_IDS
    assert "publication_consistency" in {job.name for job in JOB_DEFINITIONS}
