"""Nebenläufigkeit: Der Verein senkt die höchste Laufzeit der Claude-Verbindungen, während eine
Person gerade eine Verbindung anlegt.

Beim Senken kürzt ``put_tenant_settings`` alle offenen Verbindungen auf die neue Obergrenze
(``clamp_expiry``). ``connections.create`` liest die Obergrenze, rechnet den Ablauf und fügt die
Verbindung ein - ohne gemeinsame Sperre. Ist die neue Verbindung beim Kürzen noch nicht
festgeschrieben, sieht ``clamp_expiry`` sie nicht; sie hat die alte Obergrenze gelesen und behält
ihren langen Ablauf. Die vom Verein gesetzte Grenze gilt für diese Verbindung nie (der Ablauf wird
nur beim Anlegen, Ändern und Kürzen geprüft). Erwartet: Keine offene Verbindung läuft länger als
die Obergrenze des Vereins.

Ohne ``db``-Fixture: zwei echte Transaktionen, das Senken läuft in einem Thread.
"""
from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.routes import claude_access as routes
from app.claude_access import connections, settings_service
from app.core.config import settings
from app.core.db import engine
from app.core.features_generated import F
from app.core.security import build_current_user
from app.models import AppUser, ClaudeAccessTenant, ClaudeConnection
from tests.factories import grant_tenant_feature, make_app_user, make_tenant


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def club(monkeypatch):
    # Plattform-Notschalter ist eine einzelne, globale Zeile: nicht festgeschrieben umstellen
    monkeypatch.setattr(settings_service, "platform_enabled", lambda db: True)
    monkeypatch.setattr(settings, "claude_connector_base_url_override", "https://connect.example.test")
    session = _session()
    try:
        tenant = make_tenant(session, "Claude-Wettlauf Verein")
        grant_tenant_feature(session, tenant.id, F.CLAUDE_ACCESS.value)
        admin = make_app_user(session, "admin-claude-race@example.com", tenant_id=tenant.id, role_code="admin")
        anna = make_app_user(session, "anna-claude-race@example.com", tenant_id=tenant.id, role_code="writer")
        session.add(ClaudeAccessTenant(tenant_id=tenant.id, enabled=True, area_protocols=True, user_mode="all_allowed", max_expiry_days=365))
        session.commit()
        values = {"tenant_id": tenant.id, "admin_id": admin.id, "anna_id": anna.id}
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        # Festgeschriebene Audit-Einträge entfernen: andere Tests zählen Aktionen global
        connection.execute(text("DELETE FROM audit_log WHERE tenant_id = :tid"), {"tid": values["tenant_id"]})
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values["tenant_id"]})
        connection.commit()


def _current_user(session: Session, user_id: int):
    user = build_current_user(session, session.get(AppUser, user_id))
    user.auth_time = datetime.now(UTC)
    return user


@pytest.mark.owner_setup(reason="Vorbereitung oder Aufräumen ändert append-only-Protokolle (audit_log, erasure_journal)")
def test_connection_created_while_the_cap_is_lowered_does_not_outlive_it(club):
    errors: list[BaseException] = []

    def lower_cap() -> None:
        session = _session()
        try:
            payload = routes.TenantSettingsUpdate(enabled=True, areas=routes.AreasModel(protocols=True), user_mode="all_allowed", max_expiry_days=30)
            routes.put_tenant_settings(payload, session, _current_user(session, club["admin_id"]))
        except BaseException as exc:  # noqa: BLE001 - im Test sichtbar machen
            errors.append(exc)
        finally:
            _close(session)

    creator = _session()
    try:
        # Person legt eine Verbindung mit 300 Tagen an (erlaubt: Obergrenze 365), noch nicht festgeschrieben
        row = connections.create(
            creator, _current_user(creator, club["anna_id"]), name="Lang", expires_in_days=300, config=connections.parse_config({"protocols": {"all_templates": True}}),
        )
        connection_id = row.id
        # Währenddessen senkt der Vereins-Admin die Obergrenze auf 30 Tage
        worker = threading.Thread(target=lower_cap)
        worker.start()
        worker.join(timeout=3)
        creator.commit()
        worker.join(timeout=30)
        assert not worker.is_alive()
    finally:
        _close(creator)

    assert not errors, errors
    with Session(engine) as check:
        assert check.scalar(select(ClaudeAccessTenant.max_expiry_days).where(ClaudeAccessTenant.tenant_id == club["tenant_id"])) == 30
        expires_at = check.get(ClaudeConnection, connection_id).expires_at
        assert expires_at <= datetime.now(UTC) + timedelta(days=30, minutes=1), "Verbindung läuft länger als die Obergrenze des Vereins"
