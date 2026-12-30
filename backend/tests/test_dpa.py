"""Auftragsbearbeitungsvertrag (LEG-003) - ohne Datenbank: Schemas, Prüfsumme, Routen-Verdrahtung."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core import admin_security
from app.api.routes import admin_dpa, dpa
from app.core.security import RoleSummary
from app.services import dpa_service
from tests.factories import make_current_user

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def test_content_hash_is_sha256_of_the_utf8_text():
    import hashlib

    assert dpa_service.content_hash("Vertrag ä") == hashlib.sha256("Vertrag ä".encode("utf-8")).hexdigest()
    assert len(dpa_service.content_hash("x")) == 64
    assert dpa_service.content_hash("a") != dpa_service.content_hash("a ")


@pytest.mark.parametrize("version", ["", " ", "1.0 beta", "../1", "1/0", "x" * 33, "-1", "1.0\n2", "1.0\"x"])
def test_version_label_is_filename_safe(version):
    with pytest.raises(ValidationError):
        admin_dpa.AdminDpaVersionCreate(version=version, valid_from="2027-01-01", title="AVV", body_markdown="Text")


@pytest.mark.parametrize("version", ["1.0", "2027-01", "v2_1", "1"])
def test_valid_version_labels(version):
    assert admin_dpa.AdminDpaVersionCreate(version=version, valid_from="2027-01-01", title="AVV", body_markdown="Text").version == version


def test_create_rejects_unknown_fields_and_empty_text():
    with pytest.raises(ValidationError):
        admin_dpa.AdminDpaVersionCreate(version="1.0", valid_from="2027-01-01", title="AVV", body_markdown="")
    with pytest.raises(ValidationError):
        admin_dpa.AdminDpaVersionCreate(version="1.0", valid_from="2027-01-01", title="AVV", body_markdown="Text", published_at="2027-01-01T00:00:00Z")
    with pytest.raises(ValidationError):
        dpa.DpaAccept(version_id="00000000-0000-7000-8000-000000000000", tenant_id=5)


def test_role_label_uses_system_key_or_custom_name():
    import dataclasses
    import uuid

    user = dataclasses.replace(
        make_current_user(1, role="admin"),
        roles=(RoleSummary(public_id=uuid.uuid4(), name=None, system_key="admin"), RoleSummary(public_id=uuid.uuid4(), name="Präsidium", system_key=None)),
    )
    assert dpa._role_label(user) == "admin, Präsidium"
    assert dpa._role_label(dataclasses.replace(user, roles=())) == "-"


def test_every_admin_write_route_needs_owner_and_passkey():
    writes = [route for route in admin_dpa.router.routes if route.methods & {"POST", "PATCH", "PUT", "DELETE"}]
    assert len(writes) == 4
    for route in writes:
        calls = [dep.call for dep in route.dependant.dependencies]
        # seit RBAC Phase 1 (1.20) prüft require_admin_owner das Recht der Route aus dem Katalog
        assert admin_security.require_admin_owner in calls, route.path
        assert any("step_up" in getattr(call, "__qualname__", "").lower() for call in calls), route.path


def test_migration_gives_the_tenant_table_rls_and_no_backfill():
    spec = importlib.util.spec_from_file_location("migration_0331", BACKEND_ROOT / "alembic/versions/0331_dpa_versions.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    statements: list[str] = []
    module.op = type("Op", (), {"execute": staticmethod(statements.append)})
    module.upgrade()
    sql = "\n".join(statements)
    assert "tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE" in sql
    assert "CREATE POLICY tenant_isolation ON public.tenant_dpa_acceptance" in sql
    assert "ALTER TABLE public.tenant_dpa_acceptance ENABLE ROW LEVEL SECURITY" in sql
    assert "SECURITY DEFINER" not in sql
    assert "INSERT INTO" not in sql  # keine vorbelegte Version: nichts wird angeboten, bevor der Betreiber veröffentlicht


def test_personal_export_has_a_translated_sheet_for_dpa_acceptances():
    """Blatttitel (Excel: höchstens 31 Zeichen) und Spalten in jeder Sprache; Daten: test_privacy_personal_export.py."""
    from app.core.locale_config_generated import SUPPORTED_LOCALES
    from app.documents.strings import strings_for
    from app.services.data_export import personal

    assert personal._SECTIONS["dpa_acceptances"] == ["title", "version", "accepted_at", "role"]
    for lang in SUPPORTED_LOCALES:
        strings = strings_for(lang)
        assert 0 < len(strings["dataExport.section.dpa_acceptances"]) <= 31, lang
        for column in personal._SECTIONS["dpa_acceptances"]:
            assert f"dataExport.col.{column}" in strings, (lang, column)
