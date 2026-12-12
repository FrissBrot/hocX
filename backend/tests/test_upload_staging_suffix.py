"""Nachtlauf 2026-12-12 (dateien-fotos/eingaben): der Zwischenspeicher-Dateiname eines Uploads
übernimmt die Endung des Client-Dateinamens (`Path(name).suffix`) roh. Eine überlange Endung
(«a.xxxx…», > 255 Byte) oder ein NUL darin liess das Anlegen der Staging-Datei scheitern
(OSError ENAMETOOLONG bzw. ValueError): 500 plus Fehlerprotokoll für einen reinen Eingabefehler,
auf jedem Upload-Weg (Dokumente, Galerie, Abgabe, Pendenz)."""
import asyncio
import io

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from app.api.routes import files as files_routes
from app.core.config import settings
from app.models.entities import StoredFile
from tests.factories import make_current_user, make_tenant

PDF = b"%PDF-1.7\n%test\n"


@pytest.fixture(autouse=True)
def _isolated_storage_root(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", str(tmp_path))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "thumbnail_root", str(tmp_path / "thumbnails"))


@pytest.mark.parametrize("name", ["bericht." + "x" * 300, "bericht.pd\x00f", "bericht.pdf" + "f" * 250])
def test_document_upload_with_odd_extension_is_not_a_server_error(db, name):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="admin")
    upload = UploadFile(file=io.BytesIO(PDF), filename=name, headers=Headers({"content-type": "application/pdf"}))
    result = asyncio.run(files_routes.upload_documents(
        files=[upload], tags=None, event_id=None, submission_assignment_id=None, submission_element_ref=None,
        cycle_config_id=None, db=db, user=user,
    ))
    # kein Absturz; Typ und Name kommen aus Magic Bytes bzw. dem bereinigten Namen
    assert len(result.items) + len(result.errors) == 1
