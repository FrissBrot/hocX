"""1.13: Das Standard-Erscheinungsbild folgt dem Namen der Organisation, bis es bewusst umbenannt
wird (document_brand.name_follows_tenant, Migration 0841)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from app.api.routes import document_studio as studio
from app.documents import brand_service
from tests.factories import make_app_user, make_current_user, make_tenant

BACKEND_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    monkeypatch.setattr(db, "rollback", lambda: None)


@pytest.fixture
def world(db):
    tenant = make_tenant(db, "Pfadi Alt")
    admin = make_app_user(db, email="admin@follow.example", tenant_id=tenant.id, role_code="admin")
    return {"tenant": tenant, "admin": make_current_user(tenant.id, role="admin", user_id=admin.id)}


def _default(db, world):
    return next(item for item in studio.list_document_brands(include_archived=False, db=db, user=world["admin"]) if item.is_default)


def test_default_brand_follows_tenant_rename(db, world):
    brand = _default(db, world)
    assert brand.name == "Pfadi Alt" and brand.name_follows_tenant

    world["tenant"].name = "Pfadi Neu"
    db.flush()
    again = _default(db, world)
    assert again.name == "Pfadi Neu" and again.name_follows_tenant
    # Auch Verweise (Asset «verwendet in») zeigen den aktuellen Namen
    stored = brand_service.default_brand(db, world["tenant"].id)
    row = db.execute(
        brand_service.select(brand_service.display_name_column())
        .select_from(brand_service.DocumentBrand)
        .join(brand_service.Tenant, brand_service.Tenant.id == brand_service.DocumentBrand.tenant_id)
        .where(brand_service.DocumentBrand.id == stored.id)
    ).scalar_one()
    assert row == "Pfadi Neu"


def test_unchanged_name_on_save_keeps_following(db, world):
    brand = _default(db, world)
    saved = studio.update_document_brand(brand.id, studio.BrandUpdate(lock_version=brand.lock_version, name="Pfadi Alt"), db=db, user=world["admin"])
    assert saved.name_follows_tenant
    world["tenant"].name = "Pfadi Später"
    db.flush()
    assert _default(db, world).name == "Pfadi Später"


def test_manual_name_stays_after_tenant_rename(db, world):
    brand = _default(db, world)
    saved = studio.update_document_brand(brand.id, studio.BrandUpdate(lock_version=brand.lock_version, name="Briefpapier"), db=db, user=world["admin"])
    assert saved.name == "Briefpapier" and not saved.name_follows_tenant

    world["tenant"].name = "Pfadi Neu"
    db.flush()
    assert _default(db, world).name == "Briefpapier"

    # Wieder folgen lassen
    current = _default(db, world)
    followed = studio.update_document_brand(current.id, studio.BrandUpdate(lock_version=current.lock_version, name_follows_tenant=True), db=db, user=world["admin"])
    assert followed.name == "Pfadi Neu" and followed.name_follows_tenant


def test_pdf_organisation_name_follows_tenant(db, world):
    _default(db, world)
    world["tenant"].name = "Pfadi PDF"
    db.flush()
    stored = brand_service.default_brand(db, world["tenant"].id)
    resolved = brand_service.resolve_brand(db, world["tenant"].id, brand_service.current_revision(db, stored))
    assert resolved.organization["name"] == "Pfadi PDF"


@pytest.fixture
def migration():
    spec = importlib.util.spec_from_file_location("migration_0841", BACKEND_ROOT / "alembic/versions/0841_brand_name_follows_tenant.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_backfills_only_unrenamed_default_brands(db, migration):
    same = make_tenant(db, "Gleich")
    renamed = make_tenant(db, "Neuer Name")
    custom = make_tenant(db, "Eigen")
    brands = {}
    for tenant, name in ((same, "Gleich"), (renamed, "Alter Name"), (custom, "Briefpapier")):
        brand = brand_service.create_brand(db, tenant.id, name=name, is_default=True)
        brand.name_follows_tenant = False
        brands[tenant.id] = brand
    other = brand_service.create_brand(db, same.id, name="Gleich")  # kein Standard: bleibt
    db.execute(
        text("INSERT INTO audit_log (tenant_id, action, entity_type, entity_id, details_json) VALUES (:tenant, 'tenant.renamed', 'tenant', :tenant, CAST(:details AS jsonb))"),
        {"tenant": renamed.id, "details": '{"old_name": "Alter Name", "new_name": "Neuer Name"}'},
    )
    db.flush()

    migration.backfill(db.connection())
    db.expire_all()

    assert brands[same.id].name_follows_tenant
    assert brands[renamed.id].name_follows_tenant
    assert not brands[custom.id].name_follows_tenant
    assert not other.name_follows_tenant
    assert brand_service.display_name(db, brands[renamed.id]) == "Neuer Name"
