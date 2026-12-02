"""Nachtlauf 2026-12-01 (dokumente/eingaben): Formularfelder der Multipart-Uploads im Document
Studio und im Word-Import.

NulGuardMiddleware prüft nur JSON-Bodies; Felder und Dateinamen eines Multipart-Formulars kamen
ungeprüft bis in die Datenbank. Ein NUL-Zeichen im Asset-Namen, im Dateinamen eines Assets oder
eines Word-Import-Dokuments scheiterte dort mit DataError (HTTP 500 und Eintrag im
Fehlerprotokoll), ein sehr langer Dateiname wurde ungekürzt zum Anzeigenamen, und tief
verschachteltes JSON in ``table_roles_json`` endete mit RecursionError statt 400."""
from __future__ import annotations

import asyncio
import io

import pytest
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import select
from starlette.datastructures import Headers, UploadFile

from app import scanner
from app.api.routes import document_studio as studio
from app.api.routes import word_import as word_routes
from app.models import WordImportDocument
from tests.factories import make_app_user, make_current_user, make_template, make_tenant
from tests.word_import_fixtures import default_spec, render_docx


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    monkeypatch.setattr(db, "rollback", lambda: None)

    async def clean(contents, **kwargs):
        return ["clean"] * len(contents)

    monkeypatch.setattr(scanner, "scan_many", clean)


@pytest.fixture
def admin(db):
    tenant = make_tenant(db, "Formularfelder")
    user = make_app_user(db, email="admin@formular.example", tenant_id=tenant.id, role_code="admin")
    return make_current_user(tenant.id, role="admin", user_id=user.id)


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (16, 16), "teal").save(out, format="PNG")
    return out.getvalue()


def _upload_asset(db, admin, *, name: str | None, filename: str):
    upload = UploadFile(io.BytesIO(_png()), filename=filename, headers=Headers({"content-type": "image/png"}))
    return asyncio.run(studio.upload_document_asset(kind="image", category="logo", name=name, file=upload, db=db, user=admin))


def test_asset_name_with_nul_is_stored_without_it(db, admin):
    asset = _upload_asset(db, admin, name="Lo\x00go\x07 neu", filename="logo.png")

    assert asset.name == "Logo neu"


def test_asset_file_name_with_nul_is_stored_without_it(db, admin):
    asset = _upload_asset(db, admin, name=None, filename="ver\x00eins\tlogo.png")

    assert asset.name == "vereinslogo"


def test_asset_name_from_a_very_long_file_name_is_capped(db, admin):
    asset = _upload_asset(db, admin, name=None, filename="a" * 5000 + ".png")

    assert asset.name == "a" * 120


def test_asset_name_of_only_control_characters_falls_back_to_the_file_name(db, admin):
    asset = _upload_asset(db, admin, name="\x00\x00", filename="wappen.png")

    assert asset.name == "wappen"


def test_word_import_file_name_with_nul_is_stored_without_it(db, admin):
    template = make_template(db, admin.current_tenant_id)
    files = [UploadFile(file=io.BytesIO(render_docx(default_spec())), filename="proto\x00koll.docx", headers=Headers({"content-type": "application/octet-stream"}))]

    result = asyncio.run(word_routes.ingest_word_import_documents(template_id=template.public_id, files=files, db=db, user=admin))

    assert [document.original_filename for document in result.documents] == ["protokoll.docx"]
    stored = db.scalars(select(WordImportDocument.original_filename).where(WordImportDocument.tenant_id == admin.current_tenant_id)).all()
    assert stored == ["protokoll.docx"]


def test_deeply_nested_table_roles_json_is_a_bad_request(db, admin):
    template = make_template(db, admin.current_tenant_id)
    upload = UploadFile(file=io.BytesIO(b"x"), filename="a.docx")

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(word_routes.analyze_word_import(
            file=upload, template_id=template.public_id, protocol_date_hint=None, table_roles_json="[" * 200_000, db=db, user=admin,
        ))

    assert excinfo.value.status_code == 400
    # Erwarteter Eingabefehler: keine Ursache, also kein Eintrag im Fehlerprotokoll
    assert excinfo.value.__cause__ is None
