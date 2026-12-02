"""Einrichtung 1.11 (E1): Vereinssprache und Kanton - PATCH /tenants/{id}, Prüfung gegen die
Locale-Konfiguration und die OpenHolidays-Regionen, Rückfälle (neue Personen, Mails, Dokumente)
und der Feiertags-Vorschlag."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import holiday_sources as holiday_routes
from app.api.routes import tenants as tenant_routes
from app.core.config import settings
from app.core.locale_config_generated import DEFAULT_LOCALE, SUPPORTED_LOCALES
from app.models import Participant, Tenant
from app.schemas.participant import ParticipantCreate
from app.services import tenant_locale
from app.services.participant_service import ParticipantService
from tests.factories import make_app_user, make_current_user, make_participant, make_tenant
from tests.test_connections_holidays import fake  # noqa: F401 - Fixture (nachgebaute OpenHolidays API)

OTHER = sorted(SUPPORTED_LOCALES - {DEFAULT_LOCALE})[0]


def _admin(db, tenant, role="admin"):
    account = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code=role)
    return make_current_user(tenant.id, role=role, user_id=account.id)


def _patch(db, tenant: Tenant, user, **fields):
    return asyncio.run(tenant_routes._patch_tenant_impl(tenant_id=tenant.public_id, name=None, profile_image=None, db=db, user=user, **fields))


def _code(error) -> str | None:
    detail = error.value.detail
    return detail.get("code") if isinstance(detail, dict) else None


def test_patch_sets_language_and_region_and_audits(db, fake):  # noqa: F811
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    result = _patch(db, tenant, admin, default_language=OTHER, region_code="ch-zh")
    assert result.default_language == OTHER and result.region_code == "CH-ZH"
    details = db.scalar(text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'tenant.locale_region_changed'"), {"t": tenant.id})
    assert details["after"] == {"default_language": OTHER, "region_code": "CH-ZH"}
    # Nicht mitgeschickt = unverändert, leer = zurücksetzen
    assert _patch(db, tenant, admin).region_code == "CH-ZH"
    cleared = _patch(db, tenant, admin, default_language="", region_code="")
    assert cleared.default_language is None and cleared.region_code is None


@pytest.mark.parametrize("fields,code", [
    ({"default_language": "xx"}, "unsupported_language"),
    ({"region_code": "CH"}, "invalid_region"),
    ({"region_code": "CH-XX"}, "invalid_region"),
    ({"region_code": "CH-ZH; DROP"}, "invalid_region"),
])
def test_patch_rejects_unknown_values(db, fake, fields, code):  # noqa: F811
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    with pytest.raises(HTTPException) as error:
        _patch(db, tenant, admin, **fields)
    assert error.value.status_code == 422 and _code(error) == code
    db.refresh(tenant)
    assert tenant.default_language is None and tenant.region_code is None


def test_region_falls_back_to_format_check_without_the_api(db, monkeypatch):
    monkeypatch.setattr(settings, "openholidays_enabled", False)
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    assert _patch(db, tenant, admin, region_code="CH-BE").region_code == "CH-BE"
    with pytest.raises(HTTPException):
        _patch(db, tenant, admin, region_code="Bern")


def test_patch_needs_settings_manage_and_own_tenant(db, fake):  # noqa: F811
    tenant = make_tenant(db)
    other = make_tenant(db)
    writer = _admin(db, tenant, "writer")
    with pytest.raises(HTTPException) as error:
        _patch(db, tenant, writer, default_language=OTHER)
    assert error.value.status_code == 403
    admin = _admin(db, tenant)
    with pytest.raises(HTTPException) as error:
        _patch(db, other, admin, default_language=OTHER)
    assert error.value.status_code == 404  # fremder Mandant wie unbekannter (1.10.1, _resolve_own_tenant)
    db.refresh(other)
    assert other.default_language is None


def test_new_people_get_the_club_language(db):
    tenant = make_tenant(db)
    tenant.default_language = OTHER
    db.flush()
    # Import zuerst: ein Commit davor schliesst im Test-Fixture den Savepoint des Imports
    result = ParticipantService().import_csv(db, "Vorname;Nachname\nCsv;Person\n", tenant_id=tenant.id)
    assert len(result.imported) == 1
    # ParticipantRead zeigt die Sprache nicht: direkt in der Tabelle nachsehen
    imported = db.scalar(select(Participant).where(Participant.tenant_id == tenant.id, Participant.display_name == "Csv Person"))
    assert imported is not None and imported.preferred_language == OTHER
    created = ParticipantService().create_participant(db, ParticipantCreate(display_name="Neu"), tenant_id=tenant.id)
    assert created.preferred_language == OTHER


def test_mail_language_falls_back_for_people_who_never_logged_in(db):
    from datetime import UTC, datetime

    tenant = make_tenant(db)
    person = make_participant(db, tenant.id, "Ohne Login")
    assert tenant_locale.mail_language(db, person) == DEFAULT_LOCALE
    tenant.default_language = OTHER
    db.flush()
    assert tenant_locale.mail_language(db, person) == OTHER
    person.first_login_at = datetime.now(UTC)  # hat hocX selbst geöffnet: eigene Sprache
    assert tenant_locale.mail_language(db, person) == DEFAULT_LOCALE


def test_document_language_falls_back_to_club_language(db):
    tenant = make_tenant(db)
    assert tenant_locale.tenant_document_language(tenant) == DEFAULT_LOCALE
    tenant.default_language = OTHER
    assert tenant_locale.tenant_document_language(tenant) == OTHER
    tenant.document_language = DEFAULT_LOCALE
    assert tenant_locale.tenant_document_language(tenant) == DEFAULT_LOCALE


def test_holiday_suggestion_prefers_the_club_region(db, fake):  # noqa: F811
    tenant = make_tenant(db)
    tenant.region_code = "CH-ZH"
    db.flush()
    settings_admin = make_current_user(tenant.id, user_id=make_app_user(db, f"{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id).id,
                                       permissions=frozenset({"settings.manage"}))
    options = holiday_routes.holiday_options(country=None, db=db, user=settings_admin)
    assert options.suggested_country == "CH" and options.suggested_regions == ["CH-ZH"]
    reader = _admin(db, tenant, "reader")
    with pytest.raises(HTTPException) as error:
        holiday_routes.holiday_options(country=None, db=db, user=reader)
    assert error.value.status_code == 403


def test_participant_model_keeps_language_not_null(db):
    tenant = make_tenant(db)
    person = Participant(tenant_id=tenant.id, display_name="X")
    db.add(person)
    db.flush()
    db.refresh(person)
    assert person.preferred_language == DEFAULT_LOCALE
