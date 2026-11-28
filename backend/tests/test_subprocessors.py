"""Unterauftragsbearbeiter (LEG-004) - ohne Datenbank: Katalog, Mailtext, Schemas, Registrierung."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.api.routes import admin_subprocessors, public_catalog
from app.core.locale_config_generated import SUPPORTED_LOCALES
from app.notifications import platform as platform_notices
from app.notifications import render
from app.notifications.catalog import CATEGORIES, KINDS
from app.notifications.dispatch import ITEM_LOADERS
from app.public_links import EXEMPT_PUBLIC_ROUTES

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def test_change_notice_is_a_mandatory_mail_for_settings_managers():
    kind = KINDS[platform_notices.KIND_SUBPROCESSORS]
    category = CATEGORIES[kind.category]
    assert category.configurable is False and category.permission == "settings.manage"
    assert kind.delay.total_seconds() > 0  # mehrere Änderungen landen in einer Mail
    assert kind.group in ITEM_LOADERS and kind.group in render.FINE_RENDERERS


@pytest.mark.parametrize("lang", sorted(SUPPORTED_LOCALES))
def test_mail_renders_in_every_language_with_and_without_link(lang):
    common = dict(lang=lang, recipient_name="Anna", tenant_name="Pfadi <Muster>", base_url="https://app.example.ch", can_login=True)
    with_link = render.render(group="platform.subprocessors", items=[{"kind": platform_notices.KIND_SUBPROCESSORS, "url": "https://www.example.ch/subprocessors"}], **common)
    without = render.render(group="platform.subprocessors", items=[{"kind": platform_notices.KIND_SUBPROCESSORS, "url": None}], **common)
    assert "https://www.example.ch/subprocessors" in with_link.html and "https://www.example.ch/subprocessors" in with_link.text
    assert "/subprocessors" not in without.text
    assert with_link.subject and "email.platform" not in with_link.subject  # Schlüssel aufgelöst
    assert "<Muster>" not in with_link.html  # Vereinsname escaped


def test_public_url_only_with_a_configured_website_domain(monkeypatch):
    monkeypatch.setattr(platform_notices.settings, "traefik_website_domain", None)
    assert platform_notices.subprocessors_url() is None
    monkeypatch.setattr(platform_notices.settings, "traefik_website_domain", "www.example.ch")
    assert platform_notices.subprocessors_url() == "https://www.example.ch/subprocessors"


def test_public_route_is_registered_as_exempt_and_exposes_only_the_four_columns():
    assert "/api/public/subprocessors" in EXEMPT_PUBLIC_ROUTES
    assert set(public_catalog.PublicSubprocessorRead.model_fields) == {"name", "purpose", "country", "data_categories"}
    assert public_catalog.SUBPROCESSORS_LIMIT_PER_MINUTE > 0


def test_entries_reject_empty_overlong_and_unknown_fields():
    valid = dict(name="Anbieter", purpose="Zweck", country="Schweiz", data_categories="Kontaktdaten")
    assert admin_subprocessors.SubprocessorCreate(**valid).sort_order == 0
    for field, value in (("name", " "), ("name", "x" * 201), ("purpose", "x" * 501), ("country", ""), ("data_categories", "")):
        with pytest.raises(ValidationError):
            admin_subprocessors.SubprocessorCreate(**{**valid, field: value})
    with pytest.raises(ValidationError):
        admin_subprocessors.SubprocessorCreate(**valid, tenant_id=1)
    with pytest.raises(ValidationError):
        admin_subprocessors.SubprocessorCreate(**valid, sort_order=-1)


def test_every_admin_write_route_needs_owner_and_passkey():
    writes = [route for route in admin_subprocessors.router.routes if route.methods & {"POST", "PATCH", "PUT", "DELETE"}]
    assert len(writes) == 3
    for route in writes:
        dependencies = {getattr(dep.call, "__qualname__", "") for dep in route.dependant.dependencies}
        assert any("require_admin_owner" in name for name in dependencies), route.path
        assert any("step_up" in name.lower() for name in dependencies), route.path


def test_migration_seeds_no_providers():
    """Keine erfundenen Anbieterangaben: die Liste füllt der Betreiber."""
    spec = importlib.util.spec_from_file_location("migration_0332", BACKEND_ROOT / "alembic/versions/0332_subprocessors.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    statements: list[str] = []
    module.op = type("Op", (), {"execute": staticmethod(statements.append)})
    module.upgrade()
    sql = "\n".join(statements)
    assert "INSERT INTO subprocessor " not in sql and "INSERT INTO subprocessor(" not in sql
    assert "tenant_id" not in sql  # Plattformdaten ohne Mandantenbezug
