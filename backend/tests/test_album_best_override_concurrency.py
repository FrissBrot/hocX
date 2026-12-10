"""Nebenläufigkeit: «Beste»-Berechnung (recompute_best_of) gleichzeitig mit einem manuellen Stern.

recompute_best_of las die Album-Einträge ohne Sperre, rechnete im Speicher und schrieb is_best
zurück. Setzte jemand zwischen Lesen und Schreiben «nie als Bestes» (best_override='exclude'), schrieb
die Berechnung mit dem alten Stand den Automatik-Wert über das Ergebnis des Overrides: das Foto blieb
trotz Ausschluss als Bestes markiert (und umgekehrt bei «immer»).
Erwartet: Berechnung und Override laufen nacheinander, is_best folgt dem Override.
"""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import engine
from app.models import Tenant
from app.models.entities import GalleryImage, PhotoAlbum, PhotoAlbumItem, StoredFile
from app.services import photo_album_service
from app.services.file_service import FileService
from tests.factories import make_tenant
from tests.test_share_link_routes import _make_file

real_service = FileService()


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "storage" / "uploads"))


def _wait_until_blocked(timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if probe.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                return True
            probe.rollback()
            time.sleep(0.05)
    return False


@pytest.fixture()
def album_with_scores():
    """7 Fotos -> ein Best-of-Platz (round(7 * 0.15)); nur das erste hat eine Bewertung über dem Boden."""
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Beste parallel")
        album = PhotoAlbum(tenant_id=tenant.id, name="Beste", kind="manual")
        setup.add(album)
        setup.flush()
        public_ids = []
        for index in range(7):
            stored = _make_file(setup, tenant.id, f"{uuid.uuid4().hex[:8]}.png")
            setup.execute(
                text("UPDATE stored_file SET scan_status = 'clean', sharpness_score = :s, exposure_score = 1.0 WHERE id = :id"),
                {"s": 1000 if index == 0 else 10, "id": stored.id},
            )
            public_ids.append(stored.public_id)
        photo_album_service.add_items(setup, album, public_ids)
        setup.commit()
        ids = (tenant.id, album.id, public_ids[0])
    yield ids
    tenant_id, album_id, _top = ids
    with Session(engine) as cleanup:
        cleanup.execute(text("DELETE FROM storage_object WHERE namespace = 'main' AND key LIKE :p"), {"p": f"uploads/tenant-{tenant_id}/%"})
        cleanup.execute(delete(PhotoAlbumItem).where(PhotoAlbumItem.album_id == album_id))
        cleanup.execute(delete(GalleryImage).where(GalleryImage.tenant_id == tenant_id))
        cleanup.execute(delete(StoredFile).where(StoredFile.tenant_id == tenant_id))
        cleanup.execute(delete(PhotoAlbum).where(PhotoAlbum.id == album_id))
        cleanup.execute(delete(Tenant).where(Tenant.id == tenant_id))
        cleanup.commit()


def test_recompute_with_stale_snapshot_does_not_override_a_concurrent_exclude(album_with_scores):
    tenant_id, album_id, top_id = album_with_scores
    pool = ThreadPoolExecutor(1)
    futures = []

    def exclude_top():
        with Session(engine) as db:
            album = db.get(PhotoAlbum, album_id)
            photo_album_service.set_best_override(db, real_service, album, top_id, "exclude")

    class InterleavingService:
        """Läuft mitten in recompute_best_of (nach dem Lesen der Einträge): der Override-Aufruf
        startet jetzt und ist entweder sofort fertig (ohne Sperre) oder wartet auf die Berechnung."""

        def list_tenant_files(self, *args, **kwargs):
            futures.append(pool.submit(exclude_top))
            deadline = time.monotonic() + 3.0
            while not futures[0].done() and time.monotonic() < deadline and not _wait_until_blocked(0.2):
                pass
            return real_service.list_tenant_files(*args, **kwargs)

    try:
        with Session(engine) as db:
            album = db.get(PhotoAlbum, album_id)
            photo_album_service.recompute_best_of(db, InterleavingService(), album)
        futures[0].result(timeout=30)
    finally:
        pool.shutdown(wait=True)

    with Session(engine) as check:
        item = check.scalar(select(PhotoAlbumItem).where(PhotoAlbumItem.album_id == album_id, PhotoAlbumItem.file_id == top_id))
        assert item.best_override == "exclude"
        assert item.is_best is False, "ausgeschlossenes Foto ist trotzdem als Bestes markiert"
