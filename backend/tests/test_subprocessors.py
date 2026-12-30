"""Unterauftragsbearbeiter (LEG-004) - ohne Datenbank: Katalog, Mailtext, Schemas, Registrierung."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core import admin_security
from app.api.routes import admin_subprocessors, public_catalog
from app.core.locale_config_generated import SUPPORTED_LOCALES
from app.notifications import platform as platform_notices
from app.notifications import render
from app.notifications.catalog import CATEGORIES, KINDS
from app.notifications.dispatch import ITEM_LOADERS
from app.public_links import EXEMPT_PUBLIC_ROUTES

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def test_notice_is_a_mandatory_mail_for_settings_managers():
    kind = KINDS[platform_notices.KIND_SUBPROCESSORS]
    category = CATEGORIES[kind.category]
    assert category.configurable is False and category.permission == "settings.manage"
    assert kind.delay.total_seconds() == 0  # ausdrücklich ausgelöst, sofort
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


def test_mail_carries_the_optional_date_and_the_escaped_operator_text():
    common = dict(lang="de", recipient_name="Anna", tenant_name="Pfadi", base_url=None, can_login=True)
    item = {"kind": platform_notices.KIND_SUBPROCESSORS, "url": None, "effective_date": "2027-02-01", "message": "Wechsel <b>Hosting</b>"}
    full = render.render(group="platform.subprocessors", items=[item], **common)
    assert "Die Änderung gilt ab 01.02.2027." in full.text and "01.02.2027" in full.html
    assert "Mitteilung des Betreibers: Wechsel <b>Hosting</b>" in full.text
    assert "<b>Hosting</b>" not in full.html and "&lt;b&gt;Hosting&lt;/b&gt;" in full.html

    plain = render.render(group="platform.subprocessors", items=[{**item, "effective_date": None, "message": None}], **common)
    assert "gilt ab" not in plain.text and "Mitteilung des Betreibers" not in plain.text
    broken = render.render(group="platform.subprocessors", items=[{**item, "effective_date": "kein-datum"}], **common)
    assert "gilt ab" not in broken.text


def test_notice_schema_limits_the_text_and_rejects_unknown_fields():
    assert admin_subprocessors.SubprocessorNotice().effective_date is None
    assert admin_subprocessors.SubprocessorNotice(message="  kurz  ").message == "kurz"
    with pytest.raises(ValidationError):
        admin_subprocessors.SubprocessorNotice(message="x" * 501)
    with pytest.raises(ValidationError):
        admin_subprocessors.SubprocessorNotice(tenant_ids=[1])
    assert admin_subprocessors.NOTICE_LIMIT_PER_HOUR == 3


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
    assert len(writes) == 4  # anlegen, ändern, löschen, Vereine informieren
    for route in writes:
        calls = [dep.call for dep in route.dependant.dependencies]
        # seit RBAC Phase 1 (1.20) prüft require_admin_owner das Recht der Route aus dem Katalog
        assert admin_security.require_admin_owner in calls, route.path
        assert any("step_up" in getattr(call, "__qualname__", "").lower() for call in calls), route.path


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


# ── Änderungen seit der letzten Mitteilung (1.11) ──────────────────────────────────────


def _item(entry_id: str, name: str, **overrides) -> dict:
    return {"id": entry_id, "name": name, "purpose": "Zweck", "country": "Schweiz", "data_categories": "Alle Daten", **overrides}


def test_diff_finds_new_changed_and_removed_in_that_order():
    from app.services import subprocessor_service

    previous = [_item("a", "Alt Mail"), _item("b", "Hosting"), _item("c", "Gleich")]
    current = [_item("d", "Neu Mail"), _item("b", "Hosting", country="Deutschland und Finnland"), _item("c", "Gleich"), _item("e", "Zweiter Neuer")]

    changes = subprocessor_service.diff(previous, current)

    assert [(change["status"], change["name"]) for change in changes] == [
        ("new", "Neu Mail"), ("new", "Zweiter Neuer"), ("changed", "Hosting"), ("removed", "Alt Mail"),
    ]
    assert changes[2]["changed_fields"] == ["country"] and changes[2]["country"] == "Deutschland und Finnland"
    assert changes[3]["purpose"] == "Zweck"  # entfallene mit den damaligen Angaben


def test_diff_ignores_order_only_and_reports_renames():
    from app.services import subprocessor_service

    previous = [_item("a", "Erster"), _item("b", "Zweiter")]
    assert subprocessor_service.diff(previous, list(reversed(previous))) == []
    renamed = subprocessor_service.diff(previous, [_item("a", "Erster AG"), _item("b", "Zweiter")])
    assert renamed[0]["status"] == "changed" and renamed[0]["previous_name"] == "Erster"


def test_public_changes_drop_internal_fields_and_unknown_status():
    from app.services import subprocessor_service

    out = subprocessor_service.public_changes([
        {**_item("a", "Neu"), "status": "new", "changed_fields": []},
        {**_item("b", "Kaputt"), "status": "deleted"},
    ])
    assert out == [{"status": "new", "name": "Neu", "purpose": "Zweck", "country": "Schweiz", "data_categories": "Alle Daten", "previous_name": None}]


@pytest.mark.parametrize("lang", sorted(SUPPORTED_LOCALES))
def test_mail_lists_the_changes_like_the_popup(lang):
    changes = [
        {"status": "new", "name": "Post <Mark>", "purpose": "E-Mail-Versand", "country": "USA, Standardvertragsklauseln", "data_categories": "E-Mail-Adressen"},
        {"status": "changed", "name": "Hosting AG", "purpose": "Server", "country": "Deutschland", "data_categories": "Alle Daten", "previous_name": "Hosting GmbH"},
        {"status": "removed", "name": "Altmail", "purpose": "Bisheriger Versand", "country": "USA", "data_categories": ""},
    ]
    item = {"kind": platform_notices.KIND_SUBPROCESSORS, "url": None, "effective_date": "2027-02-01", "message": "Wechsel", "changes": changes}
    mail = render.render(group="platform.subprocessors", items=[item], lang=lang, recipient_name="Anna", tenant_name="Pfadi",
                         base_url="https://app.example.ch", can_login=True)
    for name in ("Post <Mark>", "Hosting AG", "Hosting GmbH", "Altmail", "USA, Standardvertragsklauseln"):
        assert name in mail.text
    assert "Post <Mark>" not in mail.html and "Post &lt;Mark&gt;" in mail.html
    assert "line-through" in mail.html  # entfallener Eintrag durchgestrichen
    assert "email.platform" not in mail.text and "{count}" not in mail.text
    without = render.render(group="platform.subprocessors", items=[{**item, "changes": []}], lang=lang, recipient_name="Anna",
                            tenant_name="Pfadi", base_url=None, can_login=True)
    assert "Altmail" not in without.text
