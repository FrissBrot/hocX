"""Inventar aller Plattform-Admin-Aktionen (hocX 1.20, RBAC Phase 1 Paket RB0, Register TM-05/A-10).

Hält ``app/core/platform_admin_catalog.py`` deckungsgleich mit den Routen der App, bevor die Rollen (RB1)
darauf aufbauen: jede Admin-Route hat genau ein Plattform-Recht und eine Geltung, schreibende Routen
kein Lese-Recht, Routen mit Passkey-Bestätigung ein kritisches Recht (K). Was ein ``support``-Admin heute
lesen darf, ist eingefroren (``SUPPORT_READABLE``) - eine neue Route, die nur ``get_current_admin``
verlangt, fällt hier auf. Ausserdem gezählt: verstreute Vergleiche mit der Admin-Rolle (``role ==
"owner"``), die RB1 durch Rechte ersetzt - eine neue Stelle soll gleich ein Recht prüfen.
Reine Quelltext-/Routen-Prüfung, keine Datenbank.
"""
from __future__ import annotations

import importlib
import re
from pathlib import Path

from fastapi.routing import APIRoute

from app.core import admin_security
from app.core.admin_step_up import PURPOSES, SELF_SERVICE_PURPOSES, require_step_up, step_up_proof
from app.core.platform_admin_catalog import PERMISSIONS, REDACTED_WITHOUT_TENANT_ACCESS, ROUTES, SCOPES, SELF, SUPPORT_READABLE

BACKEND = Path(__file__).resolve().parents[1]
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
# POST ohne Wirkung: Suche (Body statt Query, damit Suchbegriffe nicht im Access-Log stehen)
READING_POSTS = {"POST /api/admin/search"}


def _calls(dependant) -> set:
    found = {dependant.call}
    for sub in dependant.dependencies:
        found |= _calls(sub)
    return found


def _admin_routes() -> dict[str, set]:
    """Alle unter /api/admin eingebundenen Routen (wie test_admin_step_up: FastAPI kopiert die Routen
    nicht mehr flach nach app.routes), ohne die Anmeldung. Wert: alle Dependencies der Route."""
    main_source = (BACKEND / "app/main.py").read_text(encoding="utf-8")
    includes = re.findall(r'app\.include_router\((\w+)\.router, prefix="(/api/admin[^"]*)"', main_source)
    assert len(includes) >= 15, includes
    routes: dict[str, set] = {}
    for module_name, prefix in includes:
        if module_name == "admin_auth":
            continue
        module = importlib.import_module(f"app.api.routes.{module_name}")
        for route in module.router.routes:
            if not isinstance(route, APIRoute):
                continue
            calls = _calls(route.dependant)
            for method in route.methods - {"HEAD", "OPTIONS"}:
                routes[f"{method} {prefix}{route.path}"] = calls
    return routes


def _step_up_purposes(calls: set) -> set[str]:
    return {p for p in PURPOSES if require_step_up(p) in calls or step_up_proof(p) in calls}


def _owner_gated(calls: set) -> bool:
    if {admin_security.require_admin_owner, admin_security.require_admin_write} & calls:
        return True
    return bool(_step_up_purposes(calls) - SELF_SERVICE_PURPOSES)


def test_every_admin_route_is_in_the_inventory():
    routes = _admin_routes()
    missing = sorted(set(routes) - set(ROUTES))
    stale = sorted(set(ROUTES) - set(routes))
    assert missing == [], "Admin-Routen ohne Eintrag in core/platform_admin_catalog.py (Recht + Geltung):\n" + "\n".join(missing)
    assert stale == [], "Einträge ohne Route (entfernen):\n" + "\n".join(stale)


def test_permissions_and_scopes_are_known_and_used():
    used = {permission for permission, _ in ROUTES.values()}
    assert used - {SELF} <= set(PERMISSIONS), sorted(used - {SELF} - set(PERMISSIONS))
    assert set(PERMISSIONS) <= used, f"Rechte ohne Route: {sorted(set(PERMISSIONS) - used)}"
    assert {scope for _, scope in ROUTES.values()} <= SCOPES
    for key, (permission, scope) in ROUTES.items():
        assert (permission == SELF) == (scope == "S"), key
    for code, (klass, description) in PERMISSIONS.items():
        assert re.fullmatch(r"[a-z]+(\.[a-z_]+)+", code), code
        assert klass in {"R", "W", "K"} and description, code
        if klass == "R":
            assert code.rsplit(".", 1)[1] in {"read", "list", "search"}, code


def test_mutating_routes_never_need_only_a_read_permission():
    wrong = [
        key for key, (permission, _) in ROUTES.items()
        if key.split(" ", 1)[0] in MUTATING and permission != SELF and key not in READING_POSTS
        and PERMISSIONS[permission][0] == "R"
    ]
    assert wrong == [], f"schreibende Routen mit Lese-Recht: {wrong}"


def test_step_up_routes_have_a_critical_permission():
    """Passkey-Bestätigung heute ⇔ Recht der Klasse K (Kandidaten für Vier-Augen, RB3). Ein Recht ist K
    genau dann, wenn mindestens eine seiner Routen bestätigt wird."""
    routes = _admin_routes()
    critical_from_routes = set()
    for key, calls in routes.items():
        permission = ROUTES[key][0]
        purposes = _step_up_purposes(calls)
        if permission == SELF:
            assert purposes <= SELF_SERVICE_PURPOSES, key
            continue
        if purposes:
            critical_from_routes.add(permission)
            assert PERMISSIONS[permission][0] == "K", f"{key}: Step-up {sorted(purposes)}, Recht {permission} nicht K"
    assert critical_from_routes == {code for code, (klass, _) in PERMISSIONS.items() if klass == "K"}


def test_what_support_admins_can_read_today_is_frozen():
    """Basis der Rolle «Nur lesen» (Migration support → Nur lesen, RB1). Eine neue Route, die jeder Admin
    lesen darf, gehört bewusst hierher - oder bekommt require_admin_owner."""
    routes = _admin_routes()
    readable = {key for key, calls in routes.items() if not _owner_gated(calls) and ROUTES[key][0] != SELF}
    assert sorted(readable - SUPPORT_READABLE) == [], "neu für jeden Admin lesbar"
    assert sorted(SUPPORT_READABLE - readable) == [], "nicht mehr für jeden Admin lesbar (SUPPORT_READABLE nachführen)"
    for key in SUPPORT_READABLE:
        assert key.startswith("GET ") or key in READING_POSTS, key
        assert PERMISSIONS[ROUTES[key][0]][0] == "R", key
    # eigenes Konto (Passkeys, Step-up-Start) bleibt für jeden Admin offen
    self_routes = {key for key, (permission, _) in ROUTES.items() if permission == SELF}
    assert all(not _owner_gated(routes[key]) for key in self_routes)


def test_redacted_views_are_reads():
    assert REDACTED_WITHOUT_TENANT_ACCESS <= set(ROUTES)
    assert all(PERMISSIONS[ROUTES[key][0]][0] == "R" for key in REDACTED_WITHOUT_TENANT_ACCESS)


# Verstreute Vergleiche mit der Plattform-Admin-Rolle je Datei (Stand RB0, 28 Stellen). RB1 ersetzt sie durch
# Rechte aus dem Katalog; bis dahin soll keine neue Stelle dazukommen.
ROLE_COMPARISONS = {
    "app/admin_cli.py": 4,
    "app/api/routes/admin_backups.py": 1,
    "app/api/routes/admin_identity_verification.py": 4,
    "app/api/routes/admin_nonprofit.py": 5,
    "app/api/routes/admin_overview.py": 5,
    "app/auth_security/admin_action_alert.py": 1,
    "app/auth_security/incident_notice.py": 1,
    "app/core/admin_security.py": 2,
    "app/services/admin_user_service.py": 4,
    "app/services/nonprofit_lifecycle_service.py": 1,
}
_ROLE_COMPARISON = re.compile(r"""role\s*(?:==|!=)\s*["'](?:owner|support)["']|_is_owner\(""")


def test_platform_role_comparisons_are_inventoried():
    found = {}
    for path in sorted((BACKEND / "app").rglob("*.py")):
        count = len(_ROLE_COMPARISON.findall(path.read_text(encoding="utf-8")))
        if count:
            found[str(path.relative_to(BACKEND))] = count
    assert found == ROLE_COMPARISONS, (
        "Vergleiche mit der Plattform-Admin-Rolle geändert - neue Stellen prüfen ein Recht "
        "(core/platform_admin_catalog.py) statt owner/support; entfernte Stellen hier austragen"
    )
