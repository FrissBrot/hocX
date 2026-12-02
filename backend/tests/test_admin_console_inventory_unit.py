"""Einstellungen › Sicherheit zeigt, was gilt (Audit B-06): Inventar der Passkey-Bestätigungen und
Gültigkeit eines Bestätigungsvorgangs. Ohne Datenbank: liest nur Router und Konstanten."""
from __future__ import annotations

import re
from pathlib import Path

from app.api.routes import admin_console
from app.services.admin_mfa_service import STEP_UP_FLOW_TTL_SECONDS
from tests.test_admin_step_up import STEP_UP


def test_route_modules_match_main():
    """Jede Einbindung unter /api/admin in main.py steht in _ADMIN_ROUTE_MODULES (und umgekehrt)."""
    main_source = (Path(__file__).resolve().parents[1] / "app/main.py").read_text(encoding="utf-8")
    includes = set(re.findall(r'app\.include_router\((\w+)\.router, prefix="(/api/admin[^"]*)"', main_source))
    assert len(includes) >= 8, includes
    assert set(admin_console._ADMIN_ROUTE_MODULES) == includes


def test_step_up_inventory_equals_reviewed_list():
    """Die Seite listet genau die Routen mit Passkey-Bestätigung aus dem Review-Inventar."""
    shown = {(method, path): purpose for method, path, purpose in admin_console.step_up_inventory()}
    assert shown == STEP_UP


def test_step_up_flow_minutes_is_the_real_ttl():
    body = admin_console.settings_security()
    assert body["step_up_flow_minutes"] * 60 == STEP_UP_FLOW_TTL_SECONDS == 120
