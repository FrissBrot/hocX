"""Hilfe für Tests der Plattform-Admin-Rechte (kein Test): die zentrale Prüfung einer Route ohne App aufrufen."""
from __future__ import annotations

import re
from types import SimpleNamespace

from app.core.admin_security import CurrentAdmin, require_platform_route_permission


def check_route(admin: CurrentAdmin, key: str) -> CurrentAdmin:
    """``key`` wie im Katalog («METHODE /api/admin/pfad»); wirft HTTPException 403 ohne Recht."""
    method, path = key.split(" ", 1)
    concrete = re.sub(r"\{[^/]+\}", "x", path)
    request = SimpleNamespace(
        method=method, scope={"route": SimpleNamespace(path=path.removeprefix("/api/admin")), "path": concrete},
        url=SimpleNamespace(path=concrete),
    )
    return require_platform_route_permission(request, admin, db=None)
