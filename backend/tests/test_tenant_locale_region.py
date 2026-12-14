"""Einrichtung 1.11 (E1): Sprache der Organisation - PATCH /tenants/{id}, Prüfung gegen die
Locale-Konfiguration, Rückfälle (neue Personen, Mails, Dokumente). Der Kanton der Organisation
ist seit 1.12 entfernt (Migration 0620): ein alter Client, der ihn noch schickt, ändert nichts, und
der Feiertags-Vorschlag kommt nur noch aus den Fotostandorten."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import holiday_sources as holiday_routes
from app.api.routes import tenants as tenant_routes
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


def test_patch_sets_language_and_audits(db):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    result = _patch(db, tenant, admin, default_language=OTHER)
    assert result.default_language == OTHER
    assert "region_code" not in result.model_dump()
    details = db.scalar(text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'tenant.locale_region_changed'"), {"t": tenant.id})
    assert details["after"] == {"default_language": OTHER, "document_language": None}
    # Nicht mitgeschickt = unverändert, leer = zurücksetzen
    assert _patch(db, tenant, admin).default_language == OTHER
    assert _patch(db, tenant, admin, default_language="").default_language is None


def test_patch_rejects_unknown_language(db):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    with pytest.raises(HTTPException) as error:
        _patch(db, tenant, admin, default_language="xx")
    assert error.value.status_code == 422 and _code(error) == "unsupported_language"
    db.refresh(tenant)
    assert tenant.default_language is None


def test_region_column_is_gone(db):
    """Migration 0620: tenant.region_code existiert nicht mehr (Modell und Datenbank)."""
    assert not hasattr(Tenant, "region_code")
    columns = set(db.scalars(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'tenant'")).all())
    assert "region_code" not in columns and "default_language" in columns


def test_old_export_with_region_is_imported_without_error():
    """Mandantenexport/Klon: ein altes Archiv mit region_code wird ohne Fehler gelesen (Feld ignoriert)."""
    from app.services.tenant_transfer_common import build_row

    row = build_row(Tenant, {"name": "Alt", "region_code": "CH-BE", "default_language": "de"})
    assert row.name == "Alt" and row.default_language == "de"
    assert not hasattr(row, "region_code")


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


def test_document_language_order_dialog_template_organisation(db):
    """Export: Wahl im Export-Dialog, sonst feste Sprache der Vorlage, sonst Sprache der Organisation (1.16)."""
    from app.documents.service import document_language

    tenant = make_tenant(db)
    tenant.default_language = OTHER
    assert document_language(None, None, tenant) == OTHER
    assert document_language(None, DEFAULT_LOCALE, tenant) == DEFAULT_LOCALE
    # Dialog gewinnt vor der festen Sprache der Vorlage
    assert document_language(OTHER, DEFAULT_LOCALE, tenant) == DEFAULT_LOCALE
    assert document_language(OTHER, None, tenant) == OTHER
    assert document_language(None, None, None) == DEFAULT_LOCALE


def test_old_document_language_stays_as_exception_until_reset(db):
    """Migration 1350 lässt eine abweichende Dokumentsprache stehen; nur zurücksetzen ist möglich."""
    from app.api.routes import documents as document_routes

    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    tenant.document_language = OTHER
    db.commit()
    assert tenant_locale.tenant_document_language(tenant) == OTHER
    assert _patch(db, tenant, admin).document_language == OTHER
    # Eine neue Dokumentsprache lässt sich nicht mehr setzen
    with pytest.raises(HTTPException) as error:
        document_routes.update_document_settings(document_routes.DocumentSettings(language=DEFAULT_LOCALE), db=db, user=admin)
    assert error.value.status_code == 422
    db.refresh(tenant)
    assert tenant.document_language == OTHER
    # Zurücksetzen: Dokumente folgen wieder der Sprache der Organisation
    result = document_routes.update_document_settings(document_routes.DocumentSettings(language=None), db=db, user=admin)
    assert result.language == DEFAULT_LOCALE
    db.refresh(tenant)
    assert tenant.document_language is None


def test_reset_needs_settings_manage(db):
    from app.api.routes import documents as document_routes

    tenant = make_tenant(db)
    tenant.document_language = OTHER
    db.commit()
    reader = _admin(db, tenant, role="reader")
    with pytest.raises(HTTPException) as error:
        document_routes.update_document_settings(document_routes.DocumentSettings(language=None), db=db, user=reader)
    assert error.value.status_code == 403
    db.refresh(tenant)
    assert tenant.document_language == OTHER


def test_exception_disappears_when_organisation_language_matches(db):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    tenant.document_language = OTHER
    db.commit()
    result = _patch(db, tenant, admin, default_language=OTHER)
    assert result.default_language == OTHER and result.document_language is None
    assert tenant_locale.tenant_document_language(tenant) == OTHER


def test_holiday_suggestion_no_longer_uses_a_club_region(db, fake):  # noqa: F811
    """Ohne Fotostandorte schlägt hocX die Schweiz ohne Region vor: die Region wählt die Person."""
    tenant = make_tenant(db)
    settings_admin = make_current_user(tenant.id, user_id=make_app_user(db, f"{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id).id,
                                       permissions=frozenset({"settings.manage"}))
    options = holiday_routes.holiday_options(country=None, db=db, user=settings_admin)
    assert options.suggested_country == "CH" and options.suggested_regions == []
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
