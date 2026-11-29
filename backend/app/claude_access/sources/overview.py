"""Beschreibung der eigenen Verbindung für ``hocx_overview`` (nur Metadaten der Verbindung)."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.claude_access import connections
from app.claude_access.limits import current_limits
from app.claude_access.policy import Principal


def describe(db: Session, principal: Principal) -> dict[str, Any]:
    summary = connections.summary(db, principal.tenant_id, principal.connection.config)
    areas = [area for area in summary.get("areas", []) if principal.area_denial(area) is None]
    limits = current_limits()
    return {
        "verein": principal.tenant_name,
        "verbindung": principal.connection.name,
        "gueltig_bis": principal.connection.expires_at.isoformat(),
        "bereiche": areas,
        "filter": {key: value for key, value in summary.items() if key in areas},
        "namen_maskiert": principal.mask_names,
        "originale_fotos": principal.originals_allowed,
        "hinweise": [
            "Nur lesend. Protokolle: nur abgeschlossene; Finanzen und Bussen sind nie enthalten.",
            "Fotos: verkleinert (längste Kante 1024 px), ohne Standort, Kamera und Seriennummer.",
        ],
        "limits": {"aufrufe_pro_minute": limits.calls_per_minute, "aufrufe_pro_tag": limits.calls_per_day,
                   "bilder_pro_tag": limits.images_per_day, "originale_pro_tag": limits.originals_per_day},
    }
