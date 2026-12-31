"""Sammelstatus der Texterkennung (1.19, Design Nr. 85): nur Zahlen des eigenen Mandanten."""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import storage as route
from app.models.document_entities import DocumentExtraction
from app.services import document_read_service, document_service
from tests.document_support import document_storage, gallery_document  # noqa: F401
from tests.factories import make_current_user, make_tenant


def _set_extraction(db, document, status: str) -> None:
    extraction = db.scalar(select(DocumentExtraction).where(DocumentExtraction.document_version_id == document.current_version_id))
    if extraction is None:
        extraction = DocumentExtraction(document_version_id=document.current_version_id, status=status, warnings=[])
        db.add(extraction)
    extraction.status = status
    db.flush()


def test_counts_by_state_only_for_own_tenant(db, document_storage):  # noqa: F811
    own, other = make_tenant(db), make_tenant(db)
    for name, status in (("a.md", "ready"), ("b.md", "ready"), ("c.md", "empty"), ("d.md", "ocr_required")):
        _set_extraction(db, document_service.register_upload(db, gallery_document(db, own.id, name, b"x"), include_images=True), status)
    document_service.register_upload(db, gallery_document(db, own.id, "neu.md", b"x"), include_images=True)
    _set_extraction(db, document_service.register_upload(db, gallery_document(db, other.id, "fremd.md", b"x"), include_images=True), "ready")

    counts = document_read_service.text_recognition_summary(db, own.id)
    assert counts["searchable"] == 2 and counts["no_text"] == 1 and counts["unreadable"] == 1
    assert counts["read"] == 4 and counts["total"] == counts["read"] + counts["pending"]
    assert counts["pending"] <= 1

    body = route.get_text_recognition_summary(db=db, user=make_current_user(own.id, role="admin"))
    assert body["searchable"] == 2
    with pytest.raises(HTTPException):
        route.get_text_recognition_summary(db=db, user=make_current_user(own.id, permissions=frozenset({"files.read"})))
