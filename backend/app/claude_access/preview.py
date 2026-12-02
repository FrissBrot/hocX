"""Vorschau einer Konfiguration (Zählmodus derselben Policy, Plan 6): wie viele Protokolle, Fotos,
Alben, Pendenzen, Termine, Dateien und Abgaben die Verbindung zeigen würde, plus ein Beispielprotokoll nach Maskierung. Kein Eintrag im
Zugriffsprotokoll, keine Mengenlimits (die Person sieht nur, was sie in der App ohnehin sieht)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.claude_access import settings_service
from app.claude_access.config_schema import ConnectionConfig, to_stored
from app.claude_access.policy import Principal
from app.claude_access.rights import cut_user
from app.core.security import CurrentUser
from app.models import AppUser, ClaudeConnection

SAMPLE_CHARS = 6000


def run(db: Session, user: CurrentUser, config: ConnectionConfig, caps: settings_service.TenantCaps, *,
        counts_only: bool = False) -> dict[str, Any]:
    """``counts_only``: nur die Zahlen je Bereich (Live-Vorschau), ohne Beispielprotokoll und ohne
    die Albenzählung (eine Zählabfrage je Album)."""
    from app.claude_access.sources import events, files, photos, protocols, submissions, todos

    # Nicht gespeicherte Verbindung (transient, nie zur Session hinzugefügt)
    draft = ClaudeConnection(id=0, tenant_id=user.current_tenant_id, user_id=user.user_id, name="preview", status="active",
                             config=to_stored(config), expires_at=datetime.now(UTC) + timedelta(days=1))
    owner = db.scalar(select(AppUser).where(AppUser.id == user.user_id))
    principal = Principal(connection=draft, owner=owner, user=cut_user(user), config=config, caps=caps, tenant_name=user.current_tenant_name)
    counts: dict[str, int] = {}
    sample = None
    if principal.area_denial("protocols") is None:
        counts["protocols"] = protocols.count(db, principal)
        first = [] if counts_only else protocols.list_protocols(db, principal, protocols.ListArgs(), offset=0, limit=1)
        if first:
            protocol, template = first[0]
            rendered = protocols.render_markdown(db, principal, protocol, template)
            text = rendered.markdown
            sample = {"protocol_id": protocol.public_id, "title": protocol.title or protocol.protocol_number,
                      "markdown": text if len(text) <= SAMPLE_CHARS else text[:SAMPLE_CHARS] + "\n[…]"}
            if principal.mask_names and sample["title"]:
                sample["title"] = protocols.masker(db, principal.tenant_id).mask(sample["title"])
    if principal.area_denial("photos") is None:
        counts["photos"] = photos.count(db, principal)
        if not counts_only:
            counts["photo_albums"] = len(photos.albums(db, principal))
    for area, module in (("todos", todos), ("events", events), ("files", files), ("submissions", submissions)):
        if principal.area_denial(area) is None:
            counts[area] = module.count(db, principal)
    return {"counts": counts, "sample": sample}
