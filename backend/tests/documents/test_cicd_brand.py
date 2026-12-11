"""Katalog im CI/CD der Organisation (1.13): erweitertes Erscheinungsbild (mehrere Logos,
A4-Fusszeile, Briefpapier, eigene Schriften mit Lizenz), Vorschau und Import der Katalog-Designs
im eigenen Erscheinungsbild statt im Beispiel-CD («Aarwerk AG»), Uploads (Magic Bytes, Grenzen,
Entpacken/Rastern nur im Render-Worker) und Mandantentrennung."""
from __future__ import annotations

import asyncio
import io
import json
import struct
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import inspect, select, text
from starlette.datastructures import Headers, UploadFile

from app import scanner
from app.api.routes import document_studio as studio
from app.api.routes import documents as routes
from app.api.routes import tenants as tenant_routes
from app.documents import assets as asset_service
from app.documents import brand_service, examples, service
from app.documents.brand import BrandTokens, footer_contact_lines, parse_tokens
from app.documents.renderer import get_renderer
from app.documents.service import DocumentRequest, RenderAssets
from app.models import DocumentAsset, DocumentTemplate, Tenant
from tests.factories import make_app_user, make_current_user, make_tenant

FONT = Path(asset_service.__file__).parent / "fonts" / "Inter-Regular.ttf"


@pytest.fixture(autouse=True)
def _clean_scanner(db, monkeypatch):
    async def clean(contents, **kwargs):
        return ["clean" for _ in contents]

    monkeypatch.setattr(scanner, "scan_many", clean)
    monkeypatch.setattr(db, "rollback", lambda: None)


@pytest.fixture
def world(db):
    tenant = make_tenant(db, "Musikgesellschaft Seeblick")
    other = make_tenant(db, "Fremde Organisation")
    users = {role: make_app_user(db, email=f"{role}@seeblick.example", tenant_id=tenant.id, role_code=role) for role in ("reader", "writer", "admin")}
    foreign = make_app_user(db, email="admin@fremd-cicd.example", tenant_id=other.id, role_code="admin")
    return {
        "tenant": tenant,
        "other": other,
        **{role: make_current_user(tenant.id, role=role, user_id=user.id) for role, user in users.items()},
        "foreign": make_current_user(other.id, role="admin", user_id=foreign.id),
    }


def _png(size=(60, 30), color=(20, 60, 160)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _pdf(pages: int = 1) -> bytes:
    """A4-PDF (Briefpapier) mit ``pages`` Seiten, je eine Farbe."""
    from PIL import Image

    images = [Image.new("RGB", (595, 842), color) for color in [(230, 240, 255), (255, 240, 230), (240, 255, 230)][:pages]]
    buffer = io.BytesIO()
    images[0].save(buffer, format="PDF", save_all=True, append_images=images[1:])
    return buffer.getvalue()


def _woff2() -> bytes:
    from fontTools.ttLib import TTFont

    font = TTFont(str(FONT))
    font.flavor = "woff2"
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


def _upload(db, user, content: bytes, filename: str, *, kind="image", category=None, license_confirmed=False, pdf_page=1):
    file = UploadFile(io.BytesIO(content), filename=filename, headers=Headers({"content-type": "application/octet-stream"}))
    return asyncio.run(
        studio.upload_document_asset(kind=kind, category=category, name=None, license_confirmed=license_confirmed, pdf_page=pdf_page, file=file, db=db, user=user)
    )


def _status(excinfo) -> tuple[int, str]:
    return excinfo.value.status_code, json.dumps(excinfo.value.detail, ensure_ascii=False)


def _default_brand(db, world):
    return studio.list_document_brands(include_archived=False, db=db, user=world["admin"])[0]


def _save_tokens(db, world, brand, mutate):
    tokens = json.loads(json.dumps(brand.tokens))
    mutate(tokens)
    return studio.update_document_brand(brand.id, studio.BrandUpdate(lock_version=brand.lock_version, tokens=tokens), db=db, user=world["admin"])


# ── Schema ──────────────────────────────────────────────────────────────────


def test_old_revisions_stay_valid_and_new_fields_default_off():
    tokens = parse_tokens({"assets": {"logo": None}, "organization": {"name": "Alt"}})
    assert tokens.assets.logo_mark is None and tokens.assets.letterhead_follow is None
    assert tokens.layout.header_footer.footer_contact is False
    assert tokens.layout.stationery.enabled is False and tokens.layout.stationery.margins is None
    assert tokens.organization.phone == "" and tokens.organization.uid == ""
    with pytest.raises(ValueError):
        parse_tokens({"layout": {"header_footer": {"footer_fields": ["address", "fax"]}}})
    with pytest.raises(ValueError):
        parse_tokens({"layout": {"stationery": {"first_page_offset": 500}}})


def test_footer_lines_skip_empty_and_disabled_fields():
    tokens = BrandTokens.model_validate({
        "organization": {"address": "Seeweg 4\n6300 Zug", "phone": "041 000 00 00", "email": "info@seeblick.example", "website": "", "iban": "CH93 0076 2011 6238 5295 7", "uid": "CHE-123.456.789"},
        "layout": {"header_footer": {"footer_contact": True, "footer_text": "Gegründet 1898", "footer_fields": ["address", "email", "iban", "text"]}},
    })
    contact, details = footer_contact_lines(tokens, "Musikgesellschaft Seeblick")
    assert contact == "Musikgesellschaft Seeblick · Seeweg 4, 6300 Zug · info@seeblick.example"
    assert details == "CH93 0076 2011 6238 5295 7 · Gegründet 1898"


# ── Katalog im eigenen CI/CD ────────────────────────────────────────────────


def _branded(db, world, *, with_dark_logo=True, with_mark=False, stationery=False, footer=True):
    logo = _upload(db, world["admin"], _png(), "logo.png", category="logo")
    dark = _upload(db, world["admin"], _png(color=(250, 250, 250)), "logo-hell.png", category="logo") if with_dark_logo else None
    mark = _upload(db, world["admin"], _png((40, 40)), "signet.png", category="logo") if with_mark else None
    letterhead = _upload(db, world["admin"], _pdf(2), "briefpapier.pdf", category="letterhead") if stationery else None
    follow = _upload(db, world["admin"], _pdf(2), "briefpapier.pdf", category="letterhead", pdf_page=2) if stationery else None

    def mutate(tokens):
        tokens["colors"]["primary"] = "#7A2236"
        tokens["assets"].update(logo=str(logo.id), logo_alt=str(dark.id) if dark else None, logo_mark=str(mark.id) if mark else None)
        tokens["organization"].update(address="Seeweg 4\n6300 Zug", phone="041 000 00 00", email="info@seeblick.example", iban="CH93 0076 2011 6238 5295 7", uid="CHE-123.456.789")
        tokens["layout"]["header_footer"]["footer_contact"] = footer
        if stationery:
            tokens["assets"].update(letterhead=str(letterhead.id), letterhead_follow=str(follow.id))
            tokens["layout"]["stationery"] = {"enabled": True, "margins": {"top": 45, "right": 20, "bottom": 30, "left": 25}, "first_page_offset": 20, "hide_header": True, "hide_footer": False}

    return _save_tokens(db, world, _default_brand(db, world), mutate)


@pytest.mark.parametrize("key", ["atlas", "alpin", "signal-todos", "atlas-invitation", "kreide-members"])
def test_catalog_preview_uses_the_organisation_brand_not_the_sample_cd(db, world, key):
    brand = _branded(db, world)
    example = examples.get_example(key)
    request = DocumentRequest(document_type=example.document_type, example_key=key, data_mode="sample")
    prepared = service.prepare(db, world["reader"], world["tenant"].id, request, preview=True)
    data = prepared.compiled.data
    dumped = json.dumps(data, ensure_ascii=False)
    assert data["brand"]["colors"]["primary"] == "#7A2236"
    # Organisationsangaben aus dem eigenen Profil statt Beispielfirma
    for sample_name in ("Aarwerk", "Bergmann Bau", "lumio", "Keller & Partner", "Jugendgruppe Musterdorf"):
        assert sample_name not in dumped, (key, sample_name)
    assert "Musikgesellschaft Seeblick" in dumped
    assert [item for item in prepared.compiled.diagnostics if item.severity == "error"] == []
    assert prepared.template_source == "example" and brand.is_default


def test_dark_band_takes_the_light_logo_and_square_areas_the_mark(db, world):
    _branded(db, world, with_dark_logo=True, with_mark=True)
    prepared = service.prepare(db, world["reader"], world["tenant"].id, DocumentRequest(document_type="protocol", example_key="alpin", data_mode="sample"), preview=True)
    dumped = json.dumps(prepared.compiled.data)
    assert '"tp-logo-dark"' in dumped and '"tp-logo-box"' not in dumped
    resolved = brand_service.resolve_brand(db, world["tenant"].id, brand_service.current_revision(db, brand_service.default_brand(db, world["tenant"].id)))
    assert resolved.env["logo_dark"] == resolved.env["logo_alt"] != resolved.env["logo"]
    assert resolved.env["logo_mark"] not in (None, resolved.env["logo"]) and resolved.env["has_logo_mark"]


def test_without_variants_the_main_logo_is_used_everywhere(db, world):
    _branded(db, world, with_dark_logo=False)
    resolved = brand_service.resolve_brand(db, world["tenant"].id, brand_service.current_revision(db, brand_service.default_brand(db, world["tenant"].id)))
    assert resolved.env["logo_dark"] == resolved.env["logo"] == resolved.env["logo_mark"] and not resolved.env["has_logo_dark"]
    prepared = service.prepare(db, world["reader"], world["tenant"].id, DocumentRequest(document_type="protocol", example_key="alpin", data_mode="sample"), preview=True)
    assert '"tp-logo-box"' in json.dumps(prepared.compiled.data)


def test_thumbnail_and_preview_in_own_brand_and_original_design(db, world):
    brand = _branded(db, world)
    rendered = asyncio.run(studio.get_design_example_thumbnail("atlas", brand_id=None, variant="brand", db=db, user=world["reader"]))
    original = asyncio.run(studio.get_design_example_thumbnail("atlas", brand_id=None, variant="design", db=db, user=world["reader"]))
    assert rendered.body.startswith(b"\x89PNG") and original.body.startswith(b"\x89PNG") and rendered.body != original.body
    # Gecacht je Brand-Revision: gleiche Anfrage, gleiche Bytes; nach einer Änderung neu
    again = asyncio.run(studio.get_design_example_thumbnail("atlas", brand_id=brand.id, variant="brand", db=db, user=world["reader"]))
    assert again.body == rendered.body
    _save_tokens(db, world, _default_brand(db, world), lambda tokens: tokens["colors"].update(primary="#1E6470"))
    changed = asyncio.run(studio.get_design_example_thumbnail("atlas", brand_id=None, variant="brand", db=db, user=world["reader"]))
    assert changed.body != rendered.body
    preview = asyncio.run(routes.preview_document(DocumentRequest(document_type="protocol", example_key="atlas", data_mode="sample"), _Connected(), max_pages=2, db=db, user=world["reader"]))
    assert preview.pages and preview.template_source == "example"
    for bad in ("../system_templates", "unbekannt"):
        with pytest.raises(HTTPException) as excinfo:
            asyncio.run(studio.get_design_example_thumbnail(bad, brand_id=None, variant="brand", db=db, user=world["reader"]))
        assert excinfo.value.status_code == 404


def test_foreign_brand_is_never_rendered(db, world):
    foreign_brand = studio.list_document_brands(include_archived=False, db=db, user=world["foreign"])[0]
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(studio.get_design_example_thumbnail("atlas", brand_id=foreign_brand.id, variant="brand", db=db, user=world["reader"]))
    assert excinfo.value.status_code == 404
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(routes.preview_document(DocumentRequest(document_type="protocol", example_key="atlas", brand_id=foreign_brand.id, data_mode="sample"), _Connected(), max_pages=1, db=db, user=world["reader"]))
    assert excinfo.value.status_code == 404
    with pytest.raises(HTTPException) as excinfo:
        _import(db, world["writer"], brand_id=foreign_brand.id)
    assert excinfo.value.status_code == 404
    assert db.scalar(select(DocumentTemplate.id).where(DocumentTemplate.tenant_id == world["tenant"].id)) is None


def test_example_preview_is_preview_only(db, world):
    with pytest.raises(ValueError, match="previewOnly"):
        service.prepare(db, world["reader"], world["tenant"].id, DocumentRequest(document_type="protocol", example_key="atlas"), preview=False)


class _Connected:
    async def is_disconnected(self) -> bool:
        return False


def _import(db, user, key="atlas", *, brand_id=None, with_brand=False):
    body = studio.ExampleImport(name="Atlas", brand_id=brand_id, with_brand=with_brand)
    return asyncio.run(studio._import_design_example_impl(key, body, db=db, user=user))


def test_import_follows_the_organisation_brand_by_default(db, world):
    _branded(db, world)
    imported = _import(db, world["writer"])
    assert imported.brand_id is None and imported.catalog_key == "atlas"
    assert db.scalar(select(DocumentAsset.id).where(DocumentAsset.tenant_id == world["tenant"].id, DocumentAsset.original_name == "corporate-mark.png")) is None
    request = DocumentRequest(document_type="protocol", template_id=imported.id, revision_id=imported.draft_revision.id, data_mode="sample")
    prepared = service.prepare(db, world["writer"], world["tenant"].id, request, preview=True)
    assert prepared.compiled.data["brand"]["colors"]["primary"] == "#7A2236"
    assert "Aarwerk" not in json.dumps(prepared.compiled.data, ensure_ascii=False)


def test_import_with_another_profile_links_it(db, world):
    _default_brand(db, world)  # Standardprofil zuerst (sonst würde das neue Profil Standard)
    second = studio.create_document_brand(studio.BrandCreate(name="Jubiläum", preset="forest"), db=db, user=world["admin"])
    imported = _import(db, world["writer"], brand_id=second.id)
    assert imported.brand_id == second.id
    studio.archive_document_brand(second.id, studio.ArchiveBody(archived=True), db=db, user=world["admin"])
    with pytest.raises(HTTPException) as excinfo:
        _import(db, world["writer"], brand_id=second.id)
    assert excinfo.value.status_code == 404
    default = _default_brand(db, world)
    plain = _import(db, world["writer"], brand_id=default.id)
    assert plain.brand_id is None  # Standardprofil: Vorlage folgt dem jeweiligen Standard


# ── PDF mit Briefpapier, Fusszeile und eigener Schrift ─────────────────────


def test_pdf_with_stationery_footer_and_uploaded_font(db, world):
    from pypdf import PdfReader

    _branded(db, world, stationery=True)
    font = _upload(db, world["admin"], _woff2(), "Hausschrift.woff2", kind="font", license_confirmed=True)
    brand = _default_brand(db, world)
    _save_tokens(db, world, brand, lambda tokens: tokens["typography"].update(heading={"builtin": None, "asset_ids": [str(font.id)]}))
    request = DocumentRequest(document_type="invitation", example_key="atlas-invitation", data_mode="sample")
    prepared = service.prepare(db, world["reader"], world["tenant"].id, request, preview=True)
    data = prepared.compiled.data
    stationery = data["brand"]["stationery"]
    assert stationery["first"] and stationery["follow"] and stationery["first"] != stationery["follow"]
    assert stationery["margins"] == [45, 20, 30, 25] and stationery["hide_header"] is True
    assert stationery["first"] in prepared.compiled.files and prepared.compiled.fonts
    output = asyncio.run(get_renderer().render(data, RenderAssets(files=prepared.compiled.files, fonts=prepared.compiled.fonts), fmt="pdf"))
    reader = PdfReader(io.BytesIO(output.pdf))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "info@seeblick.example" in text and "CHE-123.456.789" in text
    assert len(reader.pages) >= 1
    # Gleiches Dokument als Vorschau (PNG) - derselbe Compile, nur andere Ausgabe
    png = asyncio.run(get_renderer().render(data, RenderAssets(files=prepared.compiled.files, fonts=prepared.compiled.fonts), fmt="png", max_pages=1, ppi=30))
    assert png.pages and png.pages[0].startswith(b"\x89PNG")


def test_stationery_switched_off_changes_nothing(db, world):
    _branded(db, world, stationery=True, footer=False)
    _save_tokens(db, world, _default_brand(db, world), lambda tokens: tokens["layout"]["stationery"].update(enabled=False))
    prepared = service.prepare(db, world["reader"], world["tenant"].id, DocumentRequest(document_type="protocol", data_mode="sample"), preview=True)
    assert prepared.compiled.data["brand"]["stationery"] is None
    dumped = json.dumps(prepared.compiled.data, ensure_ascii=False)
    assert "info@seeblick.example" not in dumped  # Fusszeile aus: keine Kontaktzeile


# ── Uploads ─────────────────────────────────────────────────────────────────


def test_font_upload_needs_license_and_converts_woff2(db, world):
    with pytest.raises(HTTPException) as excinfo:
        _upload(db, world["admin"], FONT.read_bytes(), "Inter.ttf", kind="font")
    assert excinfo.value.status_code == 422
    with pytest.raises(asset_service.AssetValidationError, match="fontLicense"):
        asyncio.run(asset_service.create_asset(db, world["tenant"].id, kind="font", filename="Inter.ttf", content=FONT.read_bytes(), user_id=None))
    asset = _upload(db, world["admin"], _woff2(), "Inter.woff2", kind="font", license_confirmed=True)
    row = db.scalar(select(DocumentAsset).where(DocumentAsset.public_id == asset.id))
    assert asset.font_family == "Inter" and asset.mime_type == "font/ttf" and row.storage_path.endswith(".ttf")
    assert row.license_confirmed_at is not None and row.license_confirmed_by is not None
    stored = asset_service.read_asset(row)
    assert stored[:4] == b"\x00\x01\x00\x00"
    details = db.execute(text("SELECT details_json FROM audit_log WHERE action = 'document_asset.upload' AND entity_id = :id"), {"id": row.id}).scalar()
    assert details is not None and details.get("license_confirmed") is True


@pytest.mark.parametrize(
    "content, filename, key",
    [
        (b"wOF2" + b"\x00" * 60, "schrift.woff", "invalidFont"),  # Endung passt nicht zum Inhalt
        (b"%PDF-1.7" + b"\x00" * 60, "schrift.woff2", "invalidFont"),
        (b"<svg xmlns='http://www.w3.org/2000/svg'/>" + b" " * 40, "schrift.ttf", "invalidFont"),
        (FONT.read_bytes(), "schrift.exe", "invalidFont"),
        (b"\x00\x01\x00\x00" + b"\x00" * (asset_service.MAX_FONT_BYTES + 1), "gross.ttf", "fontTooLarge"),
    ],
)
def test_font_upload_rejects_wrong_type_and_size(db, world, content, filename, key):
    with pytest.raises(asset_service.AssetValidationError, match=key):
        asyncio.run(asset_service.create_asset(db, world["tenant"].id, kind="font", filename=filename, content=content, user_id=None, license_confirmed=True))


def test_woff_with_huge_tables_is_rejected_before_unpacking(db, world, monkeypatch):
    """Kopf und Tabellenverzeichnis versprechen mehr als 24 MB: ablehnen, ohne zu entpacken."""
    from fontTools.ttLib import TTFont

    font = TTFont(str(FONT))
    font.flavor = "woff"
    out = io.BytesIO()
    font.save(out)
    content = bytearray(out.getvalue())
    content[44 + 12:44 + 16] = struct.pack(">I", 30 * 1024 * 1024)
    called = []

    async def never(*args, **kwargs):
        called.append(True)
        raise AssertionError("darf nicht entpacken")

    monkeypatch.setattr(get_renderer(), "unpack_font", never)
    with pytest.raises(asset_service.AssetValidationError, match="invalidFont"):
        asyncio.run(asset_service.create_asset(db, world["tenant"].id, kind="font", filename="bombe.woff", content=bytes(content), user_id=None, license_confirmed=True))
    assert called == []


def test_letterhead_pdf_is_rasterized_in_the_worker(db, world):
    first = _upload(db, world["admin"], _pdf(2), "briefpapier.pdf", category="letterhead")
    follow = _upload(db, world["admin"], _pdf(2), "briefpapier.pdf", category="letterhead", pdf_page=2)
    assert first.mime_type == "image/png" and first.category == "letterhead" and max(first.width_px, first.height_px) <= 3508
    assert first.height_px > first.width_px and follow.id != first.id
    first_row = db.scalar(select(DocumentAsset).where(DocumentAsset.public_id == first.id))
    follow_row = db.scalar(select(DocumentAsset).where(DocumentAsset.public_id == follow.id))
    assert first_row.checksum_sha256 != follow_row.checksum_sha256
    assert asset_service.read_asset(first_row).startswith(b"\x89PNG")


@pytest.mark.parametrize(
    "content, category, page, key",
    [
        (_pdf(1), "logo", 1, "invalidImage"),  # PDF nur als Briefpapier
        (_pdf(1), "letterhead", 2, "invalidPdf"),  # Seite fehlt
        (b"%PDF-1.7\n kaputt", "letterhead", 1, "invalidPdf"),
        (b"GIF89a" + b"\x00" * 40, "letterhead", 1, "invalidImage"),
    ],
)
def test_letterhead_upload_rejects(db, world, content, category, page, key):
    with pytest.raises(HTTPException) as excinfo:
        _upload(db, world["admin"], content, "datei.pdf", category=category, pdf_page=page)
    assert excinfo.value.status_code == 422
    assert db.scalar(select(DocumentAsset.id).where(DocumentAsset.tenant_id == world["tenant"].id)) is None
    with pytest.raises(asset_service.AssetValidationError, match=key):
        asyncio.run(asset_service.create_asset(db, world["tenant"].id, kind="image", filename="datei.pdf", content=content, user_id=None, category=category, pdf_page=page))


def test_uploads_need_the_brand_right(db, world):
    with pytest.raises(HTTPException) as excinfo:
        _upload(db, world["writer"], _woff2(), "Inter.woff2", kind="font", license_confirmed=True)
    assert excinfo.value.status_code == 403


def test_brand_cannot_reference_foreign_assets(db, world):
    foreign_logo = _upload(db, world["foreign"], _png(), "fremd.png", category="logo")
    brand = _default_brand(db, world)
    for slot in ("logo_mark", "letterhead_follow"):
        with pytest.raises(HTTPException) as excinfo:
            _save_tokens(db, world, brand, lambda tokens, slot=slot: tokens["assets"].update({slot: str(foreign_logo.id)}))
        assert excinfo.value.status_code == 422


# ── Logo der Organisation entfernen ─────────────────────────────────────────


def test_remove_tenant_logo(db, world):
    from app.core.storage import MAIN, get_object_store

    tenant = db.get(Tenant, world["tenant"].id)
    key = f"uploads/tenant-profiles/tenant-{tenant.id}-test.png"
    get_object_store().put_bytes(db, MAIN, key, _png(), content_type="image/png")
    tenant.profile_image_path = key
    db.flush()
    with pytest.raises(HTTPException) as excinfo:
        tenant_routes.delete_tenant_profile_image(tenant.public_id, db=db, user=world["reader"])
    assert excinfo.value.status_code == 403
    with pytest.raises(HTTPException) as excinfo:
        tenant_routes.delete_tenant_profile_image(tenant.public_id, db=db, user=world["foreign"])
    assert excinfo.value.status_code == 404
    result = tenant_routes.delete_tenant_profile_image(tenant.public_id, db=db, user=world["admin"])
    assert result.profile_image_url is None
    db.refresh(tenant)
    assert tenant.profile_image_path is None
    assert db.execute(text("SELECT count(*) FROM audit_log WHERE action = 'tenant.profile_image_removed' AND tenant_id = :t"), {"t": tenant.id}).scalar() == 1
    # Zweimal entfernen ist kein Fehler
    assert tenant_routes.delete_tenant_profile_image(tenant.public_id, db=db, user=world["admin"]).profile_image_url is None


def test_migration_0850_columns(db):
    columns = {item["name"] for item in inspect(db.get_bind()).get_columns("document_asset")}
    assert {"license_confirmed_at", "license_confirmed_by"} <= columns


def test_example_preview_rejects_another_document_type(db, world):
    from app.documents.context import DocumentNotFoundError

    with pytest.raises(DocumentNotFoundError):
        service.prepare(db, world["reader"], world["tenant"].id, DocumentRequest(document_type="custom", example_key="atlas", data_mode="sample"), preview=True)


def test_upload_workers_are_never_reused(db, world):
    renderer = get_renderer()
    before = {id(worker) for worker in renderer._idle}
    _upload(db, world["admin"], _pdf(1), "briefpapier.pdf", category="letterhead")
    after = {id(worker) for worker in renderer._idle}
    assert after <= before  # der Worker des Uploads kam nicht in den Pool zurück


def test_thumbnail_of_archived_profile_is_not_found(db, world):
    _default_brand(db, world)
    second = studio.create_document_brand(studio.BrandCreate(name="Alt", preset="forest"), db=db, user=world["admin"])
    studio.archive_document_brand(second.id, studio.ArchiveBody(archived=True), db=db, user=world["admin"])
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(studio.get_design_example_thumbnail("atlas", brand_id=second.id, variant="brand", db=db, user=world["reader"]))
    assert excinfo.value.status_code == 404


# ── Mitgelieferte Schriften (1.13) ─────────────────────────────────────────


def test_every_builtin_font_file_exists_with_its_family_and_licence():
    from fontTools.ttLib import TTFont

    from app.documents.builtin_fonts import BUILTIN_FONT_FILES
    from app.documents.renderer import FONTS_DIR

    assert len(BUILTIN_FONT_FILES) >= 14
    for key, font in BUILTIN_FONT_FILES.items():
        for variant in font.variants:
            path = FONTS_DIR / f"{font.prefix}-{variant}.ttf"
            assert path.is_file(), path
            names = TTFont(str(path), lazy=True)["name"]
            assert (names.getDebugName(16) or names.getDebugName(1)) == font.family, (key, variant)
            cmap = TTFont(str(path), lazy=True).getBestCmap()
            assert all(ord(char) in cmap for char in "äöüÄÖÜéèàçêôœ«»’€ß"), (key, variant)
        assert any(FONTS_DIR.glob(f"LICENSE-{font.prefix}*.txt")) or key in ("liberation_sans", "liberation_serif"), key


def test_builtin_font_route_serves_only_listed_files(db, world):
    response = studio.get_builtin_font("SourceSerif4-BoldItalic.ttf", user=world["reader"])
    assert response.media_type == "font/ttf" and len(response.body) > 10_000
    for bad in ("RobotoSlab-Italic.ttf", "../brand.py", "NotoColorEmoji.ttf", "LICENSE-Lato.txt"):
        with pytest.raises(HTTPException) as excinfo:
            studio.get_builtin_font(bad, user=world["reader"])
        assert excinfo.value.status_code == 404


@pytest.mark.parametrize("key", ["source_serif_4", "montserrat", "roboto_slab", "ibm_plex_sans"])
def test_builtin_font_is_embedded_in_the_pdf(db, world, key):
    from pypdf import PdfReader

    from app.documents.builtin_fonts import BUILTIN_FONT_FILES

    _save_tokens(db, world, _default_brand(db, world), lambda tokens: tokens["typography"].update(heading={"builtin": key, "asset_ids": []}, body={"builtin": key, "asset_ids": []}))
    prepared = service.prepare(db, world["reader"], world["tenant"].id, DocumentRequest(document_type="protocol", example_key="atlas", data_mode="sample"), preview=True)
    output = asyncio.run(get_renderer().render(prepared.compiled.data, RenderAssets(files=prepared.compiled.files, fonts=prepared.compiled.fonts), fmt="pdf"))
    fonts = set()
    for page in PdfReader(io.BytesIO(output.pdf)).pages:
        for ref in (page["/Resources"].get("/Font") or {}).values():
            fonts.add(str(ref.get_object().get("/BaseFont")))
    prefix = BUILTIN_FONT_FILES[key].family.replace(" ", "")
    assert any(prefix in name.replace(" ", "") for name in fonts), (key, fonts)


# ── Logo der Organisation als Rückfall (1.13) ───────────────────────────────


def _tenant_with_logo(db, world, color=(200, 20, 20)):
    from app.core.storage import MAIN, get_object_store

    tenant = db.get(Tenant, world["tenant"].id)
    key = f"uploads/tenant-profiles/tenant-{tenant.id}-fallback.png"
    get_object_store().put_bytes(db, MAIN, key, _png(color=color), content_type="image/png")
    tenant.profile_image_path = key
    db.flush()
    return tenant


def test_profile_without_logo_uses_the_organisation_logo(db, world):
    _tenant_with_logo(db, world)
    brand = brand_service.default_brand(db, world["tenant"].id) or brand_service.ensure_default_brand(db, world["tenant"].id)
    resolved = brand_service.resolve_brand(db, world["tenant"].id, brand_service.current_revision(db, brand))
    assert resolved.env["logo"] and resolved.env["logo_dark"] == resolved.env["logo"] == resolved.env["logo_mark"]
    assert resolved.env["header_show_logo"] and not resolved.env["has_logo_dark"]
    assert "tenant-logo" in resolved.asset_checksums
    prepared = service.prepare(db, world["reader"], world["tenant"].id, DocumentRequest(document_type="protocol", example_key="atlas", data_mode="sample"), preview=True)
    assert resolved.env["logo"] in prepared.compiled.files


def test_own_document_logo_wins_over_the_organisation_logo(db, world):
    _tenant_with_logo(db, world)
    _branded(db, world, with_dark_logo=False)
    resolved = brand_service.resolve_brand(db, world["tenant"].id, brand_service.current_revision(db, brand_service.default_brand(db, world["tenant"].id)))
    assert resolved.env["logo"]
    # Seit 1.15 ist das Signet ohne eigenes Bild das Organisationslogo (nicht das Dokument-Logo)
    assert "tenant-logo" in resolved.asset_checksums and resolved.env["logo_mark"] != resolved.env["logo"]
    assert resolved.env["has_logo_mark"] is True


def test_organisation_logo_changes_the_design_hash(db, world):
    request = DocumentRequest(document_type="protocol", example_key="atlas", data_mode="sample")
    without = service.prepare(db, world["reader"], world["tenant"].id, request, preview=True)
    _tenant_with_logo(db, world)
    with_logo = service.prepare(db, world["reader"], world["tenant"].id, request, preview=True)
    assert without.design_hash != with_logo.design_hash
