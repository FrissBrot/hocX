"""Strg+K (routes/search.search_files) findet dieselben Dateien wie die Dateiliste (routes/files.list_files),
auch vertrauliche mit MFA-Sitzung (1.19: «Protokoll Arbeitsweekend 2026.pdf» fehlte, die DOCX gleichen
Namens erschien)."""
from __future__ import annotations

import uuid
from dataclasses import replace

import pytest

from app.api.routes import files as files_route
from app.api.routes import search as route
from app.models import StoredFile
from app.models.entities import GalleryImage
from app.schemas.search import GlobalSearchQuery
from tests.factories import make_current_user, make_tenant

CONFIDENTIAL = 2


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    monkeypatch.setattr(route, "enforce_rate_limit", lambda *args, **kwargs: None)


def _upload(db, tenant_id: int, name: str, mime: str, *, level: int = 1) -> StoredFile:
    stored = StoredFile(tenant_id=tenant_id, original_name=name, mime_type=mime, storage_path=f"uploads/{uuid.uuid4().hex}",
                        scan_status="clean", classification=level)
    db.add(stored)
    db.flush()
    db.add(GalleryImage(tenant_id=tenant_id, stored_file_id=stored.id))
    db.flush()
    return stored


def _list(db, user, search: str) -> list[str]:
    items = files_route.list_files(skip=0, limit=60, source=None, album_id=None, exclude_album_id=None, share_pending=None,
                                   only_images=False, exclude_images=True, media_kind=None, search=search, tags=None,
                                   sort_by="created_at", sort_dir="desc", date_from=None, date_to=None, upload_job_id=None,
                                   near=None, near_km=None, time_marker_id=None, db=db, user=user)
    return sorted(item.original_name for item in items)


@pytest.mark.parametrize("query", ["Arbeitsweekend", "Protokoll Arbeitsweekend 2026", "arbeitsweekend 2026", "Protokoll"])
def test_search_files_matches_file_list_for_confidential_and_internal(db, query):
    tenant = make_tenant(db, f"Verein {uuid.uuid4().hex[:6]}")
    _upload(db, tenant.id, "Protokoll Arbeitsweekend 2026.pdf", "application/pdf", level=CONFIDENTIAL)
    _upload(db, tenant.id, "Protokoll Arbeitsweekend 2026.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    admin = make_current_user(tenant.id, role="admin")
    assert admin.mfa_verified and admin.max_classification >= CONFIDENTIAL
    listed = _list(db, admin, query)
    found = sorted(file.name for file in route.global_search(GlobalSearchQuery.model_construct(q=query), db=db, user=admin).files)
    assert listed == ["Protokoll Arbeitsweekend 2026.docx", "Protokoll Arbeitsweekend 2026.pdf"]
    assert found == listed


def test_exact_name_ranks_above_other_matches_within_the_group_limit(db):
    """Nur GROUP_LIMIT Dokumente je Suche: die Datei mit dem ganzen Suchtext im Namen kommt vor Dateien,
    die nur einzelne Wörter treffen - auch die vertrauliche (Phrasen-Bonus, photo_search)."""
    tenant = make_tenant(db, f"Verein {uuid.uuid4().hex[:6]}")
    for index in range(route.GROUP_LIMIT + 3):
        _upload(db, tenant.id, f"Protokoll Sitzung {index} 2026.pdf", "application/pdf")
    _upload(db, tenant.id, "Protokoll Arbeitsweekend 2026.pdf", "application/pdf", level=CONFIDENTIAL)
    _upload(db, tenant.id, "Protokoll Arbeitsweekend 2026.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    admin = make_current_user(tenant.id, role="admin")
    for query in ("Protokoll Arbeitsweekend 2026", "Arbeitsweekend 2026", "Arbeitsweekend"):
        names = [file.name for file in route.global_search(GlobalSearchQuery.model_construct(q=query), db=db, user=admin).files]
        assert set(names[:2]) == {"Protokoll Arbeitsweekend 2026.docx", "Protokoll Arbeitsweekend 2026.pdf"}, (query, names)
    # Ohne Stufe «vertraulich» fehlt nur die vertrauliche Datei (wie in der Dateiliste)
    reader = make_current_user(tenant.id, role="admin", max_classification=1)
    names = [file.name for file in route.global_search(GlobalSearchQuery.model_construct(q="Arbeitsweekend"), db=db, user=reader).files]
    assert names == ["Protokoll Arbeitsweekend 2026.docx"] and _list(db, reader, "Arbeitsweekend") == names
    # Sitzung ohne MFA-Nachweis: beide Wege höchstens «intern» (content_access.clearance_for)
    no_mfa = replace(admin, mfa_verified=False)
    names = [file.name for file in route.global_search(GlobalSearchQuery.model_construct(q="Arbeitsweekend"), db=db, user=no_mfa).files]
    assert names == ["Protokoll Arbeitsweekend 2026.docx"] and _list(db, no_mfa, "Arbeitsweekend") == names
