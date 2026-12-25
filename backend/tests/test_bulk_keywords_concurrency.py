"""Nebenläufigkeit: Sammel-Schlagwörter (Fotos und Ablage) bei gleichzeitiger Änderung.

file_keywords.bulk_update las die Schlagwörter jeder Datei ohne Sperre, mischte sie im Speicher und
schrieb die ganze Liste zurück (wie früher bulk_update_tags). Zwei Personen, die gleichzeitig
verschiedene Schlagwörter an dieselben Dateien hängten, überschrieben sich: das Schlagwort der
zuerst committenden Person ging still verloren. Erwartet: beide sind danach an der Datei.
"""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import engine
from app.models import Tenant
from app.models.entities import GalleryImage, StoredFile
from app.services import file_keywords
from tests.factories import make_tenant
from tests.test_share_link_routes import _make_file


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "storage" / "uploads"))


def _wait_until_blocked(timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if probe.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                return True
            probe.rollback()
            time.sleep(0.05)
    return False


@pytest.fixture()
def photo():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Keywords parallel")
        stored_file = _make_file(setup, tenant.id, f"{uuid.uuid4().hex[:8]}.png")
        setup.commit()
        ids = (tenant.id, stored_file.id, stored_file.public_id)
    yield ids
    tenant_id = ids[0]
    with Session(engine) as cleanup:
        cleanup.execute(text("DELETE FROM storage_object WHERE namespace = 'main' AND key LIKE :p"), {"p": f"uploads/tenant-{tenant_id}/%"})
        cleanup.execute(delete(GalleryImage).where(GalleryImage.tenant_id == tenant_id))
        cleanup.execute(delete(StoredFile).where(StoredFile.tenant_id == tenant_id))
        cleanup.execute(delete(Tenant).where(Tenant.id == tenant_id))
        cleanup.commit()


def test_parallel_bulk_keyword_adds_keep_both(photo):
    tenant_id, file_id, public_id = photo

    def second_adds():
        with Session(engine) as db:
            return file_keywords.bulk_update(db, tenant_id, [public_id], ["beta"], [])

    pool = ThreadPoolExecutor(1)
    first = Session(engine)
    try:
        original_commit = first.commit
        first.commit = first.flush
        file_keywords.bulk_update(first, tenant_id, [public_id], ["alpha"], [])
        first.commit = original_commit
        future = pool.submit(second_adds)
        _wait_until_blocked()
        first.commit()
        future.result(timeout=30)
    finally:
        first.rollback()
        first.close()
        pool.shutdown(wait=True)

    with Session(engine) as check:
        keywords = sorted(check.get(StoredFile, file_id).keywords or [])
    assert keywords == ["alpha", "beta"], f"Schlagwort ging verloren: {keywords}"
