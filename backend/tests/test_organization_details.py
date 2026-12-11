"""1.15: Stammdaten der Organisation (Kontakt- und Rechnungsangaben) - Prüfung der Formate, Rechte,
Fusszeile der Dokumente (folgt der Organisation, Übersteuerung im Brand-Profil), Zerlegen freier
Adressen beim Update (Migration 1030) und Logo der Organisation in der Bibliothek."""
from __future__ import annotations

import importlib.util
import io
from pathlib import Path

import pytest
from fastapi import HTTPException
from PIL import Image
from pydantic import ValidationError

from app.api.routes import document_studio as studio
from app.api.routes import organization_details as routes
from app.core.storage import MAIN, get_object_store
from app.documents import brand_service, tenant_logo
from app.documents.brand import BrandTokens, effective_contact, footer_contact_lines
from sqlalchemy import text

from app.models import DocumentAsset
from app.services import organization_details_service as service
from tests.factories import make_app_user, make_current_user, make_tenant

BACKEND_ROOT = Path(__file__).resolve().parents[1]

VALID_CH_IBAN = "CH93 0076 2011 6238 5295 7"
VALID_LI_IBAN = "LI21 0881 0000 2324 013A A"
VALID_DE_IBAN = "DE89 3704 0044 0532 0130 00"
VALID_UID = "CHE-123.456.788"  # Prüfziffer 8 für 12345678


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    monkeypatch.setattr(db, "rollback", lambda: None)


# ── Formate ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("iban", [VALID_CH_IBAN, VALID_LI_IBAN, VALID_DE_IBAN, "ch9300762011623852957"])
def test_valid_ibans(iban):
    assert service.iban_valid(iban)


@pytest.mark.parametrize("iban", ["CH93 0076 2011 6238 5295 8", "CH93 0076 2011 6238 5295", "DE89 3704 0044 0532 0130 0", "XX00", "IBAN"])
def test_invalid_ibans(iban):
    assert not service.iban_valid(iban)


def test_uid_is_checked_when_it_starts_with_che_and_free_otherwise():
    assert service.normalize_uid("che123456788") == VALID_UID
    assert service.normalize_uid("CHE-123.456.788 MWST") == f"{VALID_UID} MWST"
    with pytest.raises(service.OrganizationDetailsError) as wrong:
        service.normalize_uid("CHE-123.456.789")
    assert wrong.value.code == "uid_check_digit"
    with pytest.raises(service.OrganizationDetailsError):
        service.normalize_uid("CHE-12.345")
    # Handelsregister frei
    assert service.normalize_uid("Handelsregister Kanton Obwalden CH-140.6.000.123-4") == "Handelsregister Kanton Obwalden CH-140.6.000.123-4"


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("email", "kein-at.example", "email_invalid"),
        ("website", "nicht gültig", "website_invalid"),
        ("phone", "041 abc", "phone_invalid"),
        ("iban", "CH00 0000 0000 0000 0000 0", "iban_invalid"),
        ("postal_code", "60721", "postal_code_invalid"),
    ],
)
def test_invalid_values_are_rejected_with_a_code(field, value, code):
    with pytest.raises(service.OrganizationDetailsError) as excinfo:
        service.validate(service.OrganizationDetailsData(**{field: value}))
    assert (excinfo.value.field, excinfo.value.code) == (field, code)


def test_lengths_and_unknown_fields_are_limited():
    with pytest.raises(ValidationError):
        service.OrganizationDetailsData(street="x" * 71)
    with pytest.raises(ValidationError):
        service.OrganizationDetailsData(fax="1")
    with pytest.raises(ValidationError):
        service.OrganizationDetailsData(country="Schweiz")
    # Zeilenumbrüche und Steuerzeichen in einzeiligen Feldern werden Leerzeichen
    assert service.OrganizationDetailsData(city="Sachseln\n").city == "Sachseln"


# ── Route: Rechte, Mandant, Audit ────────────────────────────────────────────


def test_settings_managers_read_and_write_only_their_own_organization(db):
    tenant = make_tenant(db, "Stammdaten A")
    other = make_tenant(db, "Stammdaten B")
    account = make_app_user(db, email="admin@stammdaten.example", tenant_id=tenant.id, role_code="admin")
    admin = make_current_user(tenant.id, role="admin", user_id=account.id)
    other_admin = make_current_user(other.id, role="admin")

    empty = routes.get_organization_details(db=db, user=admin)
    assert empty.iban == "" and empty.country == "CH"
    body = service.OrganizationDetailsData(street="Sagengässli", house_number="4A", postal_code="6072", city="Sachseln", iban=VALID_CH_IBAN.lower(), uid="che123456788", email="info@verein.example")
    saved = routes.update_organization_details(body, db=db, user=admin)
    assert saved.iban == "CH9300762011623852957" and saved.uid == VALID_UID
    # fremder Mandant sieht nichts davon
    assert routes.get_organization_details(db=db, user=other_admin).street == ""
    details = db.execute(text("SELECT details_json FROM audit_log WHERE action = 'tenant.organization_details_changed' AND tenant_id = :t"), {"t": tenant.id}).scalar_one()
    assert "iban" in details["fields"] and VALID_CH_IBAN.replace(" ", "") not in str(details)

    for role in ("reader", "writer", "kassier"):
        user = make_current_user(tenant.id, role=role)
        with pytest.raises(HTTPException) as read:
            routes.get_organization_details(db=db, user=user)
        assert read.value.status_code == 403
        with pytest.raises(HTTPException) as write:
            routes.update_organization_details(service.OrganizationDetailsData(city="X"), db=db, user=user)
        assert write.value.status_code == 403

    with pytest.raises(HTTPException) as invalid:
        routes.update_organization_details(service.OrganizationDetailsData(iban="CH00"), db=db, user=admin)
    assert invalid.value.status_code == 422 and invalid.value.detail == {"code": "iban_invalid", "field": "iban"}


# ── Fusszeile: folgt der Organisation, Übersteuerung im Profil ──────────────


DETAILS = {
    **service.OrganizationDetailsData().model_dump(),
    "street": "Sagengässli",
    "house_number": "4A",
    "postal_code": "6072",
    "city": "Sachseln",
    "phone": "041 000 00 00",
    "email": "info@verein.example",
    "bank_name": "Musterbank",
    "iban": "CH9300762011623852957",
    "uid": VALID_UID,
    "footer_note": "Gemeinnützig",
}


def _tokens(**layout) -> BrandTokens:
    return BrandTokens.model_validate({"layout": {"header_footer": {"footer_contact": True, **layout}}})


def test_footer_follows_the_organization_single_line():
    contact, details = footer_contact_lines(_tokens(), "Pfadi Muster", DETAILS)
    assert contact == "Pfadi Muster · Sagengässli 4A, 6072 Sachseln · 041 000 00 00 · info@verein.example"
    assert details == f"Musterbank · IBAN CH93 0076 2011 6238 5295 7 · {VALID_UID} · Gemeinnützig"


def test_footer_multi_line_address_and_hidden_fields():
    tokens = _tokens(footer_address_format="multi", footer_fields=["address", "email", "uid"])
    contact, details = footer_contact_lines(tokens, "Pfadi Muster", DETAILS)
    assert contact == "Pfadi Muster\nSagengässli 4A\n6072 Sachseln\ninfo@verein.example"
    assert details == VALID_UID


def test_profile_overrides_only_its_own_fields_and_the_address_as_a_unit():
    tokens = BrandTokens.model_validate({
        "organization": {"email": "kasse@verein.example", "street": "Postweg", "house_number": "1", "postal_code": "9490", "city": "Vaduz", "country": "LI"},
        "layout": {"header_footer": {"footer_contact": True, "footer_text": "Eigen"}},
    })
    values = effective_contact(tokens, DETAILS)
    assert values["email"] == "kasse@verein.example" and values["phone"] == "041 000 00 00"
    assert values["address"] == ["Postweg 1", "LI-9490 Vaduz"] and values["text"] == "Eigen"
    # Freitext aus der Zeit vor 1.15 gilt unverändert
    legacy = BrandTokens.model_validate({"organization": {"address": "Alte Strasse 1\n6000 Luzern"}})
    assert effective_contact(legacy, DETAILS)["address"] == ["Alte Strasse 1", "6000 Luzern"]


def test_resolved_brand_uses_the_stored_organization_details(db):
    tenant = make_tenant(db, "Fusszeile Org")
    account = make_app_user(db, email="admin@fusszeile.example", tenant_id=tenant.id, role_code="admin")
    admin = make_current_user(tenant.id, role="admin", user_id=account.id)
    routes.update_organization_details(service.OrganizationDetailsData(street="Sagengässli", house_number="4A", postal_code="6072", city="Sachseln"), db=db, user=admin)
    resolved = brand_service.resolve_brand(db, tenant.id, None, tokens=_tokens())
    assert resolved.env["footer_contact"] is True
    assert resolved.env["footer_contact_line"] == "Fusszeile Org · Sagengässli 4A, 6072 Sachseln"
    assert resolved.organization["place"] == "Sachseln"


# ── Bestand: freie Adresse zerlegen (Migration 1030) ─────────────────────────


@pytest.fixture(scope="module")
def migration():
    spec = importlib.util.spec_from_file_location("migration_1030", BACKEND_ROOT / "alembic/versions/1030_organization_details.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Sagengässli 4A, 6072 Sachseln", {"street": "Sagengässli", "house_number": "4A", "postal_code": "6072", "city": "Sachseln", "address_extra": "", "country": "CH"}),
        ("Bahnhofstrasse 12\n8001 Zürich", {"street": "Bahnhofstrasse", "house_number": "12", "postal_code": "8001", "city": "Zürich"}),
        ("c/o Muster\nHauptstrasse 5\n3000 Bern 1\nSchweiz", {"street": "Hauptstrasse", "house_number": "5", "address_extra": "c/o Muster", "city": "Bern 1", "country": "CH"}),
        ("Rue du Lac 3bis, 1006 Lausanne", {"street": "Rue du Lac", "house_number": "3bis", "postal_code": "1006"}),
        ("12, rue de la Gare, 2000 Neuchâtel", {"street": "rue de la Gare", "house_number": "12", "city": "Neuchâtel"}),
        ("Via Nassa 7, CH-6900 Lugano", {"street": "Via Nassa", "house_number": "7", "postal_code": "6900", "city": "Lugano"}),
        ("Postfach 123, 6002 Luzern", {"street": "", "house_number": "", "address_extra": "Postfach 123", "city": "Luzern"}),
        ("Im Feld, 6000 Luzern", {"street": "Im Feld", "house_number": "", "postal_code": "6000"}),
        ("Städtle 1\nFL-9490 Vaduz", {"street": "Städtle", "house_number": "1", "postal_code": "9490", "city": "Vaduz", "country": "LI"}),
        ("Hauptstrasse 12-14, 4051 Basel", {"street": "Hauptstrasse", "house_number": "12-14", "city": "Basel"}),
    ],
)
def test_free_text_addresses_are_split(migration, raw, expected):
    parsed = migration._parse_address(raw)
    assert {key: parsed[key] for key in expected} == expected


@pytest.mark.parametrize("raw", ["Beim Schulhaus hinten links", "Musterverein\nirgendwo"])
def test_unclear_addresses_stay_complete_in_the_extra_line(migration, raw):
    parsed = migration._parse_address(raw)
    assert parsed == {"address_extra": ", ".join(line for line in raw.splitlines())}


def test_migration_converters_validate_like_the_service(migration):
    assert migration._convert("iban", "Raiffeisen, IBAN CH93 0076 2011 6238 5295 7") == {"iban": "CH9300762011623852957", "bank_name": "Raiffeisen"}
    assert migration._convert("iban", "CH93 0076 2011 6238 5295 8") is None
    assert migration._convert("uid", "CHE-123.456.788 MWST") == {"uid": f"{VALID_UID} MWST"}
    assert migration._convert("uid", "CHE-123.456.789") is None
    assert migration._convert("email", "kaputt") is None
    assert migration._LIMITS == {key: value for key, value in service.LIMITS.items()}


# ── Logo der Organisation in der Bibliothek ──────────────────────────────────


def _png(color: str) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(out, format="PNG")
    return out.getvalue()


def _set_logo(db, tenant, color: str, name: str) -> None:
    from app.core.config import settings

    prefix = Path(settings.upload_root).resolve().relative_to(Path(settings.storage_root).resolve()).as_posix()
    key = f"{prefix}/tenant-profiles/tenant-{tenant.id}-{name}.png"
    get_object_store().put_bytes(db, MAIN, key, _png(color), content_type="image/png")
    tenant.profile_image_path = key
    db.flush()


def test_tenant_logo_lands_once_in_the_library_and_follows_changes(db):
    tenant = make_tenant(db, "Logo Bibliothek")
    other = make_tenant(db, "Logo fremd")
    account = make_app_user(db, email="admin@logo.example", tenant_id=tenant.id, role_code="admin")
    admin = make_current_user(tenant.id, role="admin", user_id=account.id)
    _set_logo(db, tenant, "teal", "a")
    _set_logo(db, other, "red", "b")

    # Bestand: erstes Öffnen der Bibliothek legt den Eintrag an (Kategorie Logos), nur für den eigenen Mandanten
    listed = studio.list_document_assets(kind=None, db=db, user=admin)
    logos = [item for item in listed if item.tenant_logo]
    assert len(logos) == 1 and logos[0].category == "logo"
    assert db.query(DocumentAsset).filter(DocumentAsset.tenant_id == other.id).count() == 0
    first = tenant_logo.tenant_logo_asset(db, tenant.id)
    first_id, first_checksum = first.public_id, first.checksum_sha256

    # Idempotent
    assert tenant_logo.ensure_tenant_logo_asset(db, tenant.id) is False

    # Ersetzen: derselbe Eintrag, neue Datei, keine Dublette
    _set_logo(db, tenant, "navy", "c")
    assert tenant_logo.ensure_tenant_logo_asset(db, tenant.id) is True
    replaced = tenant_logo.tenant_logo_asset(db, tenant.id)
    assert replaced.public_id == first_id and replaced.checksum_sha256 != first_checksum
    assert db.query(DocumentAsset).filter(DocumentAsset.tenant_id == tenant.id).count() == 1

    # Entfernen: unbenutzt → gelöscht
    tenant.profile_image_path = None
    db.flush()
    assert tenant_logo.ensure_tenant_logo_asset(db, tenant.id) is True
    assert db.query(DocumentAsset).filter(DocumentAsset.tenant_id == tenant.id).count() == 0


def test_removed_tenant_logo_keeps_a_used_library_entry_as_plain_image(db):
    tenant = make_tenant(db, "Logo verwendet")
    _set_logo(db, tenant, "olive", "d")
    tenant_logo.ensure_tenant_logo_asset(db, tenant.id)
    asset = tenant_logo.tenant_logo_asset(db, tenant.id)
    brand_service.create_brand(db, tenant.id, name="Mit Signet", tokens=BrandTokens.model_validate({"assets": {"logo_mark": str(asset.public_id)}}))

    tenant.profile_image_path = None
    db.flush()
    tenant_logo.ensure_tenant_logo_asset(db, tenant.id)
    kept = db.query(DocumentAsset).filter(DocumentAsset.id == asset.id).one()
    assert kept.tenant_logo_source is None


def test_signet_follows_the_tenant_logo_until_the_profile_sets_its_own(db):
    tenant = make_tenant(db, "Signet folgt")
    resolved = brand_service.resolve_brand(db, tenant.id, None, tokens=BrandTokens())
    assert resolved.env["has_logo_mark"] is False and resolved.env["logo_mark"] is None
    _set_logo(db, tenant, "purple", "e")
    resolved = brand_service.resolve_brand(db, tenant.id, None, tokens=BrandTokens())
    assert resolved.env["has_logo_mark"] is True and resolved.env["logo_mark"] == resolved.env["logo"]
