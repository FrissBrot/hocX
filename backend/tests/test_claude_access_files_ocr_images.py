"""Erkannter Bildtext im Bereich «Dateien» des Connectors/Assistenten (Entscheid 22.12.2026, 1.19).

Bilder aus Dateien/Abgaben (Texterkennung) sind über ``file_text_search``/``file_get_text`` erreichbar -
nur ihr Text, nie das Bild. Nie: Fotos der Galerie, fremde Mandanten, Stufe über dem Kanal, ohne
``photos.read`` bzw. (Abgabe) ohne ``submissions.read``. Im Assistenten läuft alles durch ANON.

Nur erfundene Testdaten. Läuft in der äusseren Testtransaktion (conftest.db).
"""
from __future__ import annotations

import uuid
from dataclasses import replace

from sqlalchemy import select

from app.claude_access.anon import load_known_entities
from app.claude_access.assistant_context import ASSISTANT_AREAS, build_assistant_principal
from app.claude_access.sources import files as file_source
from app.core.permissions import P
from app.models import Document, DocumentExtraction, DocumentFile, DocumentVersion, GalleryImage, StoredFile, SubmissionUploadFile
from tests.test_claude_access import _call, _connection, _payload, _user, club, connector_settings, jpeg  # noqa: F401 - Fixtures
from tests.test_claude_access_areas import _submission, areas  # noqa: F401 - Fixture
from tests.test_claude_access_tool_context import _run

CONFIDENTIAL = 2


def _image(db, tenant_id: int, name: str, content: str, *, path: str = "documents", assignment_id: int | None = None,
           gallery: bool = True) -> StoredFile:
    """Bild mit fertiger Texterkennung. ``path="documents"``: Dokument-Uploadweg der Dateien (OCR-Herkunft),
    ``path="gallery"``: Foto der Galerie."""
    stored = StoredFile(tenant_id=tenant_id, original_name=name, mime_type="image/png",
                        storage_path=f"uploads/tenant-{tenant_id}/{path}/{uuid.uuid4().hex}.png")
    db.add(stored)
    db.flush()
    if gallery:
        db.add(GalleryImage(tenant_id=tenant_id, stored_file_id=stored.id, submission_assignment_id=assignment_id))
    document = Document(tenant_id=tenant_id, source_kind="upload", display_name=name)
    db.add(document)
    db.flush()
    version = DocumentVersion(document_id=document.id, version_number=1)
    db.add(version)
    db.flush()
    document.current_version_id = version.id
    db.add(DocumentFile(document_version_id=version.id, stored_file_id=stored.id, role="original"))
    db.add(DocumentExtraction(document_version_id=version.id, status="ready", plain_text=content, char_count=len(content), ocr_applied=True))
    db.flush()
    return stored


def _token(db, person, config):
    _row, token, _ = _connection(db, person, config)
    return token


def _assistant(db, person, *, permissions: frozenset[str] | None = None):
    user = _user(db, person)
    if permissions is not None:
        user = replace(user, permissions=permissions)
    return build_assistant_principal(user, areas=ASSISTANT_AREAS, known=load_known_entities(db, person.tenant_id))


def _ids(result) -> list[str]:
    return [hit["datei"]["id"] for hit in _payload(result)["treffer"]]


def test_file_image_text_is_found_and_readable(db, areas):  # noqa: F811
    image = _image(db, areas["tenant"].id, "aushang.png", "Aushang: Nachtruhe im Lager ab 22 Uhr")
    token = _token(db, areas["anna"], {"files": {"mask_names": False}})
    result = _call(db, token, "file_text_search", {"query": "Nachtruhe"})
    assert _ids(result) == [str(image.public_id)]
    assert _payload(result)["treffer"][0]["texterkennung"] is True
    text_result = _call(db, token, "file_get_text", {"file_id": str(image.public_id)})
    data = _payload(text_result)
    assert data["status"] == "ok" and data["texterkennung"] is True
    assert "Nachtruhe" in text_result.text
    # Die Dateiliste bleibt bei Dokumenten (kein Bild als «Dokument»)
    listed = _payload(_call(db, token, "files_search", {}))["dateien"]
    assert str(image.public_id) not in {item["id"] for item in listed}


def test_submission_image_text_is_found(db, areas):  # noqa: F811
    assignment, _pdf = _submission(db, areas["tenant"].id, "Lagerfotos", "beleg.pdf", "PDF-ABGABE")
    image = _image(db, areas["tenant"].id, "abgabe.png", "Quittung Zeltmiete", path="abgabebox", gallery=False)
    upload_id = db.scalar(
        select(SubmissionUploadFile.upload_id).where(SubmissionUploadFile.stored_file_id == _pdf.id)
    )
    db.add(SubmissionUploadFile(upload_id=upload_id, stored_file_id=image.id, sort_index=1))
    db.flush()
    # Abgabe-Quelle nur aus den im Bereich Abgaben einzeln gewählten Aufträgen (wie Dokumente, M2)
    files = {"sources": ["submission_upload"], "mask_names": False}
    without = _token(db, areas["anna"], {"files": files})
    assert _ids(_call(db, without, "file_text_search", {"query": "Zeltmiete"})) == []
    token = _token(db, areas["anna"], {"files": files,
                                       "submissions": {"assignment_ids": [str(assignment.public_id)], "mask_names": False}})
    assert _ids(_call(db, token, "file_text_search", {"query": "Zeltmiete"})) == [str(image.public_id)]
    # Assistent: kein Bereich Abgaben, also auch kein Abgabe-Bildtext
    assert _payload(_run(db, _assistant(db, areas["anna"]), "file_text_search", {"query": "Zeltmiete"}))["treffer"] == []


def test_gallery_photos_foreign_tenant_and_confidential_never(db, areas):  # noqa: F811
    tenant, other = areas["tenant"], areas["other"]
    photo = _image(db, tenant.id, "foto.png", "GALERIETEXT Zelt", path="gallery")
    foreign = _image(db, other.id, "fremd.png", "GALERIETEXT fremd")
    secret = _image(db, tenant.id, "geheim.png", "GALERIETEXT geheim")
    secret.classification = CONFIDENTIAL
    db.flush()
    token = _token(db, areas["anna"], {"files": {"mask_names": False}})
    assert _ids(_call(db, token, "file_text_search", {"query": "GALERIETEXT"})) == []
    for stored in (photo, foreign, secret):
        result = _call(db, token, "file_get_text", {"file_id": str(stored.public_id)})
        assert result.outcome != "ok", stored.original_name
    assert file_source.verify(db, _assistant(db, areas["anna"]), [photo.public_id, foreign.public_id, secret.public_id]) == set()


def test_image_text_needs_photos_read_like_the_app(db, areas):  # noqa: F811
    image = _image(db, areas["tenant"].id, "plakat.png", "Plakat Sommerlager Anmeldung")
    with_photos = _assistant(db, areas["anna"])
    assert file_source.verify(db, with_photos, [image.public_id]) == {image.public_id}
    only_files = _assistant(db, areas["anna"], permissions=frozenset({P.FILES_READ.value, P.MEETINGS_READ.value}))
    assert file_source.verify(db, only_files, [image.public_id]) == set()
    assert _payload(_run(db, only_files, "file_text_search", {"query": "Plakat"}))["treffer"] == []


def test_assistant_gets_image_text_pseudonymised(db, areas):  # noqa: F811
    _image(db, areas["tenant"].id, "notiz.png", "Anna Muster bringt das Zelt mit")
    result = _run(db, _assistant(db, areas["anna"]), "file_text_search", {"query": "Zelt"})
    hits = _payload(result)["treffer"]
    assert len(hits) == 1
    assert "Anna" not in result.text and "Muster" not in result.text


def test_video_and_non_ocr_images_stay_blocked():
    for mime in ("video/mp4", "image/gif", "image/svg+xml"):
        stored = StoredFile(tenant_id=1, original_name="x", mime_type=mime, storage_path="x")
        try:
            file_source.ensure_text_allowed(stored)
        except Exception:  # noqa: BLE001 - ToolDenied erwartet
            continue
        raise AssertionError(mime)
    file_source.ensure_text_allowed(StoredFile(tenant_id=1, original_name="x", mime_type="image/png", storage_path="x"))
    file_source.ensure_text_allowed(StoredFile(tenant_id=1, original_name="x", mime_type="application/pdf", storage_path="x"))


def test_word_original_attached_to_a_protocol_never_reaches_claude(db, areas, club):  # noqa: F811
    """1.19: Protokollanhänge (Word-Originale) bekommen PDF-Ansicht und Text - Connector und
    Assistent bekommen den Text trotzdem nie (word_import_legacy.attachment_file_ids)."""
    from app.models import ProtocolImage
    from tests.factories import make_protocol_element, make_protocol_element_block

    tenant = areas["tenant"]
    block = make_protocol_element_block(db, make_protocol_element(db, club["final"].id, sort_index=9).id, {})
    original = _image(db, tenant.id, "original.docx", "WORDORIGINAL Sitzung", path="documents", gallery=False)
    original.mime_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=original.id, sort_index=0))
    db.flush()
    token = _token(db, areas["anna"], {"files": {"mask_names": False}})
    assert _ids(_call(db, token, "file_text_search", {"query": "WORDORIGINAL"})) == []
    assert _call(db, token, "file_get_text", {"file_id": str(original.public_id)}).outcome != "ok"
    assert _payload(_run(db, _assistant(db, areas["anna"]), "file_text_search", {"query": "WORDORIGINAL"}))["treffer"] == []
