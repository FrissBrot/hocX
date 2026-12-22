"""Zuschnitt/Entzerrung von Beleg-/Dokumentbildern vor der Texterkennung (hocX 1.19, Paket B+):
Erkennung im Sandbox-Kindprozess, Vorschlag nicht-destruktiv, Übernehmen/Anpassen/Verwerfen."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, update

from app.api.routes import managed_documents as route
from app.models.document_entities import DocumentExtraction, DocumentFile, DocumentJob
from app.schemas.documents import DocumentCropDecision
from app.services import document_crop_service, document_service
from app.services import document_processing_service as processing
from app.services.documents import ocr, sandbox
from app.services.documents.parsers import image as image_parser
from tests.document_support import document_storage, gallery_document, savepoint_rollback  # noqa: F401
from tests.factories import make_current_user, make_tenant

OWNER = "test-worker"


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    monkeypatch.setattr(route, "enforce_rate_limit", lambda *args, **kwargs: None)
CORNERS = [(0.22, 0.12), (0.8, 0.18), (0.76, 0.88), (0.18, 0.84)]


def _receipt_photo(text: str = "Quittung Zeltmiete") -> bytes:
    """Heller, schräg liegender «Beleg» mit Text auf dunklem Tisch."""
    from PIL import Image, ImageDraw, ImageFont

    width, height = 1600, 1200
    paper = Image.new("L", (900, 1000), 250)
    ImageDraw.Draw(paper).text((60, 420), text, fill=0, font=ImageFont.load_default(size=64))
    canvas = Image.new("L", (width, height), 40)
    rotated = paper.rotate(8, expand=True, fillcolor=40)
    canvas.paste(rotated, ((width - rotated.width) // 2, (height - rotated.height) // 2))
    buffer = io.BytesIO()
    canvas.save(buffer, format="PNG")
    return buffer.getvalue()


def _limits():
    return sandbox.Limits(timeout_seconds=90, memory_bytes=1024 * 1024 * 1024)


# ── Erkennung ─────────────────────────────────────────────────────────────────


def test_detects_the_receipt_edges_and_ignores_a_plain_image():
    import numpy as np
    from PIL import Image

    gray = np.asarray(Image.open(io.BytesIO(_receipt_photo())).convert("L"))
    quad = image_parser.detect_quad(gray)
    assert quad is not None and 0 < quad.confidence <= 1
    tl, tr, br, bl = quad.corners
    assert tl[0] < tr[0] and bl[0] < br[0] and tl[1] < bl[1] and tr[1] < br[1]
    assert image_parser.detect_quad(np.full((600, 800), 200, dtype=np.uint8)) is None


@pytest.mark.parametrize(("corners", "ok"), [
    (CORNERS, True),
    ([(0, 0), (1, 0), (1, 1), (0, 1)], True),
    ([(0, 0), (1, 1), (1, 0), (0, 1)], False),  # verdreht (nicht konvex)
    ([(0, 0), (0.05, 0), (0.05, 0.05), (0, 0.05)], False),  # zu klein
    ([(0, 0), (1.2, 0), (1, 1), (0, 1)], False),
    ([(0, 0), (1, 0), (1, 1)], False),
])
def test_corner_validation(corners, ok):
    assert image_parser.valid_corners(corners) is ok


def test_crop_mode_and_state_keep_the_persons_decision():
    assert document_crop_service.crop_mode(None) == "auto"
    assert document_crop_service.crop_mode({"status": "rejected"}) == "none"
    assert document_crop_service.crop_mode({"status": "adjusted", "applied": CORNERS}) == CORNERS
    assert document_crop_service.next_state(None, detected=None, applied=None) is None
    assert document_crop_service.next_state(None, detected={"confidence": 1}, applied=CORNERS)["status"] == "proposed"
    kept = document_crop_service.next_state({"status": "rejected", "decided_at": "x"}, detected=None, applied=None)
    assert kept["status"] == "rejected" and kept["decided_at"] == "x"


def test_sandbox_crops_and_ocr_reads_the_receipt(tmp_path):
    if not ocr.ocr_available():
        pytest.skip("Tesseract nicht installiert")
    result = ocr.ocr_image_with_crop(_receipt_photo(), work_dir=tmp_path, limits=_limits())
    assert result.applied is not None and result.preview_png is not None
    assert "auto_cropped" in result.parsed.warnings
    assert "Zeltmiete" in " ".join(block["text"] for block in result.parsed.blocks)
    # Verworfen: ganzes Bild, kein Vorschaubild, Vorschlag trotzdem bekannt
    plain = ocr.ocr_image_with_crop(_receipt_photo(), work_dir=tmp_path, limits=_limits(), crop_mode="none")
    assert plain.applied is None and plain.preview_png is None and plain.detected is not None


# ── Worker und Entscheidung ──────────────────────────────────────────────────


def _run_extract(db, document):
    job = db.scalar(select(DocumentJob).where(DocumentJob.document_version_id == document.current_version_id,
                                             DocumentJob.kind == "extract"))
    db.execute(update(DocumentJob).where(DocumentJob.id == job.id).values(
        status="running", lease_owner=OWNER, lease_expires_at=datetime.now(UTC) + timedelta(minutes=10), attempts=DocumentJob.attempts + 1))
    db.commit()
    db.expire_all()
    return processing.process_job(db, job.id, OWNER)


def _preview_count(db, document) -> int:
    return len(list(db.scalars(select(DocumentFile).where(DocumentFile.document_version_id == document.current_version_id,
                                                       DocumentFile.role == "preview"))))


@pytest.mark.usefixtures("savepoint_rollback")
def test_worker_stores_proposal_and_decisions_are_non_destructive(db, document_storage):
    if not ocr.ocr_available():
        pytest.skip("Tesseract nicht installiert")
    tenant = make_tenant(db)
    original = gallery_document(db, tenant.id, "beleg.png", _receipt_photo())
    checksum = original.checksum_sha256
    document = document_service.register_upload(db, original, include_images=True)
    _run_extract(db, document)
    extraction = db.scalar(select(DocumentExtraction).where(DocumentExtraction.document_version_id == document.current_version_id))
    assert extraction.crop["status"] == "proposed" and len(extraction.crop["applied"]) == 4
    assert _preview_count(db, document) == 1 and "Zeltmiete" in extraction.plain_text

    admin = make_current_user(tenant.id, role="admin")
    read = route.get_document_crop(document.public_id, db=db, user=admin)
    assert read.status == "proposed" and read.preview_url and read.preview_url.endswith("/files/preview")

    rejected = route.decide_document_crop(document.public_id, DocumentCropDecision(action="reject"), db=db, user=admin)
    assert rejected.status == "rejected" and rejected.processing and rejected.preview_url is None
    _run_extract(db, document)
    db.expire_all()
    extraction = db.scalar(select(DocumentExtraction).where(DocumentExtraction.document_version_id == document.current_version_id))
    assert extraction.crop["status"] == "rejected" and extraction.crop["applied"] is None and _preview_count(db, document) == 0

    adjusted = route.decide_document_crop(
        document.public_id, DocumentCropDecision(action="adjust", corners=[list(point) for point in CORNERS]), db=db, user=admin)
    assert adjusted.status == "adjusted"
    _run_extract(db, document)
    db.expire_all()
    extraction = db.scalar(select(DocumentExtraction).where(DocumentExtraction.document_version_id == document.current_version_id))
    assert extraction.crop["status"] == "adjusted" and extraction.crop["applied"][0] == list(CORNERS[0])
    assert _preview_count(db, document) == 1
    # Original unverändert
    db.refresh(original)
    assert original.checksum_sha256 == checksum


def _with_crop(db, tenant_id: int):
    stored_file = gallery_document(db, tenant_id, "beleg.png", b"\x89PNG\r\n\x1a\n")
    document = document_service.register_upload(db, stored_file, include_images=True)
    db.add(DocumentExtraction(document_version_id=document.current_version_id, status="ready", warnings=[],
                              crop={"status": "proposed", "detected": {"confidence": 0.9}, "applied": [list(p) for p in CORNERS]}))
    db.flush()
    return document


@pytest.mark.usefixtures("savepoint_rollback")
def test_decision_needs_photo_write_rights_and_own_tenant(db, document_storage):
    own, other = make_tenant(db), make_tenant(db)
    document = _with_crop(db, own.id)
    reader = make_current_user(own.id, permissions=frozenset({"files.read", "photos.read", "meetings.read"}))
    assert route.get_document_crop(document.public_id, db=db, user=reader).status == "proposed"
    with pytest.raises(HTTPException) as denied:
        route.decide_document_crop(document.public_id, DocumentCropDecision(action="accept"), db=db, user=reader)
    assert denied.value.status_code == 403
    stranger = make_current_user(other.id, role="admin")
    for call in (lambda: route.get_document_crop(document.public_id, db=db, user=stranger),
                 lambda: route.decide_document_crop(document.public_id, DocumentCropDecision(action="accept"), db=db, user=stranger)):
        with pytest.raises(HTTPException) as hidden:
            call()
        assert hidden.value.status_code == 404
    accepted = route.decide_document_crop(document.public_id, DocumentCropDecision(action="accept"), db=db,
                                          user=make_current_user(own.id, role="admin"))
    assert accepted.status == "accepted"


@pytest.mark.usefixtures("savepoint_rollback")
def test_invalid_corners_are_rejected(db, document_storage):
    tenant = make_tenant(db)
    document = _with_crop(db, tenant.id)
    with pytest.raises(HTTPException) as invalid:
        route.decide_document_crop(document.public_id, DocumentCropDecision(
            action="adjust", corners=[[0, 0], [1, 1], [1, 0], [0, 1]]), db=db, user=make_current_user(tenant.id, role="admin"))
    assert invalid.value.status_code == 422


@pytest.mark.usefixtures("savepoint_rollback")
def test_no_crop_decisions_for_non_images_and_none_while_reading(db, document_storage):
    tenant = make_tenant(db)
    admin = make_current_user(tenant.id, role="admin")
    pdf = document_service.register_upload(db, gallery_document(db, tenant.id, "sample.md"))
    db.add(DocumentExtraction(document_version_id=pdf.current_version_id, status="ready", warnings=[]))
    db.flush()
    with pytest.raises(HTTPException) as not_image:
        route.decide_document_crop(pdf.public_id, DocumentCropDecision(action="adjust", corners=[list(p) for p in CORNERS]),
                                   db=db, user=admin)
    assert not_image.value.status_code == 404

    document = _with_crop(db, tenant.id)
    db.execute(update(DocumentJob).where(DocumentJob.document_version_id == document.current_version_id).values(status="running"))
    with pytest.raises(HTTPException) as busy:
        route.decide_document_crop(document.public_id, DocumentCropDecision(action="reject"), db=db, user=admin)
    assert busy.value.status_code == 409


@pytest.mark.usefixtures("savepoint_rollback")
def test_rotated_corners_that_collapse_when_ordered_are_rejected(db, document_storage):
    tenant = make_tenant(db)
    document = _with_crop(db, tenant.id)
    diamond = [[0.5, 0.1], [0.9, 0.5], [0.5, 0.9], [0.1, 0.5]]
    with pytest.raises(HTTPException) as invalid:
        route.decide_document_crop(document.public_id, DocumentCropDecision(action="adjust", corners=diamond), db=db,
                                   user=make_current_user(tenant.id, role="admin"))
    assert invalid.value.status_code == 422
