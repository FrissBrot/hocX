"""Security-Audit 2026-11-28, B-02 (Teil 1): Systemcheck «aktives Plattform-Admin-Konto ohne
Passkey». Solange ein Konto keinen Passkey hat, genügt das Passwort für die Ersteinrichtung - nach
ADMIN_WITHOUT_PASSKEY_WARNING_AGE warnen /admin/system und ntfy."""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core.locale_config_generated import SUPPORTED_LOCALES
from app.schemas.admin import HealthCheckRead
from app.services import system_alert_service, system_health_service

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
KEY = "admin_without_passkey"
LIMIT = system_health_service.ADMIN_WITHOUT_PASSKEY_WARNING_AGE


def _admin(db, *, age: timedelta, active: bool = True):
    from app.models import PlatformAdmin

    admin = PlatformAdmin(
        email=f"ops-{secrets.token_hex(6)}@example.org", password_hash="x", display_name="Ops",
        is_active=active, created_at=NOW - age,
    )
    db.add(admin)
    db.flush()
    return admin


def _passkey(db, admin, *, locked: bool = False) -> None:
    from app.models import UserMfaFactor

    db.add(UserMfaFactor(
        platform_admin_id=admin.id, factor_type="webauthn", label="Key",
        webauthn_credential_id=secrets.token_urlsafe(16), webauthn_public_key_pem="pem", webauthn_rp_id="admin.hocx.example",
        locked_at=NOW if locked else None,
    ))
    db.flush()


def _count(db) -> int:
    check = system_health_service._check_admin_without_passkey(db, NOW)
    assert check.key == KEY
    assert check.status == ("warning" if check.params["count"] else "ok")
    assert check.params["hours"] == round(LIMIT.total_seconds() / 3600)
    return check.params["count"]


def test_old_active_admin_without_passkey_is_a_warning(db):
    # Die Test-Datenbank teilen sich alle Tests (Bootstrap-Konto): gezählt wird relativ zum Ausgangswert.
    base = _count(db)
    _admin(db, age=LIMIT + timedelta(minutes=1))
    assert _count(db) == base + 1
    check = system_health_service._check_admin_without_passkey(db, NOW)
    assert check.status == "warning"


def test_new_inactive_or_enrolled_admins_do_not_count(db):
    base = _count(db)
    _admin(db, age=LIMIT - timedelta(minutes=1))  # noch innerhalb der Frist
    _admin(db, age=timedelta(days=30), active=False)  # deaktiviert: keine Anmeldung möglich
    enrolled = _admin(db, age=timedelta(days=30))
    _passkey(db, enrolled)
    # Ein gesperrter Passkey zählt wie in prepare_login als vorhanden (kein setup_required);
    # dafür meldet der Check admin_passkeys.
    locked = _admin(db, age=timedelta(days=30))
    _passkey(db, locked, locked=True)
    assert _count(db) == base


def test_passkey_enrollment_clears_the_warning(db):
    base = _count(db)
    admin = _admin(db, age=timedelta(days=3))
    assert _count(db) == base + 1
    _passkey(db, admin)
    assert _count(db) == base


def test_check_is_part_of_collect_checks(db):
    checks = {check.key: check for check in system_health_service.collect_checks(db, NOW)}
    assert KEY in checks
    assert checks[KEY].status in ("ok", "warning")


# --- ohne Datenbank: Texte für ntfy und Oberfläche ---------------------------------------------


def test_check_is_wired_into_collect_checks_source():
    import inspect

    assert f'_run_check("{KEY}"' in inspect.getsource(system_health_service.collect_checks)


def test_alert_texts_for_ntfy():
    assert system_alert_service._CHECK_TITLES_DE[KEY] == "Plattform-Admin-Konten ohne Passkey"
    assert system_alert_service._CHECK_PROBLEM_TITLES_DE[KEY] == "Aktives Plattform-Admin-Konto ohne Passkey"
    message = system_alert_service._check_message(HealthCheckRead(key=KEY, status="warning", params={"count": 2, "hours": 24}))
    assert "2 " in message and "24 Stunden" in message and "Passkey" in message


def test_translations_exist_in_every_locale():
    messages = Path(__file__).resolve().parents[2] / "frontend" / "messages"
    if not messages.is_dir():  # Backend-Image ohne Frontend-Quellen
        import pytest

        pytest.skip("frontend/messages nicht vorhanden")
    for locale in SUPPORTED_LOCALES:
        # Namespace admin liegt als Ordner admin/<teil>.json (Teildateien, Keys unverändert)
        parts = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((messages / locale / "admin").glob("*.json"))]
        entry = next(part["system"]["checks"][KEY] for part in parts if KEY in part.get("system", {}).get("checks", {}))
        assert set(entry) == {"title", "detail", "problem"}
        assert "{count, number}" in entry["detail"] and "{hours, number}" in entry["detail"]
