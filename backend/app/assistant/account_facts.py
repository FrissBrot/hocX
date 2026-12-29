"""«Mein Konto / unsere Organisation» für den KI-Assistenten (hocX 1.20, Analyse N8).

hocX bestimmt die Angaben selbst mit der App-Sitzung der fragenden Person (``data_service`` legt sie als
``AssistantPrincipal.facts`` ab); das Werkzeug ``my_account`` gibt nur diese festen Werte aus. Keine Daten
anderer Personen: eigene Rollen (Bezeichnung), eigene Rechte je Bereich (feste Codes), Schalter des Assistenten,
Kontingent sowie - nur mit «Einstellungen verwalten», wie in der App - Abo, Speicher und Anzahl aktiver Zugangslinks.
Zahlen rechnet hocX (Kontingent, Speicher in MB, Anzahl Links).
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser

_logger = logging.getLogger("hocx.assistant")

# Rechte, die nur «lesen» bedeuten; alle anderen eines Bereichs gelten als «bearbeiten/verwalten»
_READ_SUFFIXES = (".read", ".read_all", ".use", ".view")
# Bereiche ohne Aussage für die Person (Plattform, interne Lesenachweise)
_SKIP_PREFIXES = ("platform",)


def rights_by_area(permissions: frozenset[str]) -> list[dict[str, str]]:
    """Eigene Rechte je Bereich als feste Codes: ``{"bereich": "files", "stufe": "lesen"|"bearbeiten"}``."""
    levels: dict[str, str] = {}
    for key in sorted(permissions):
        area, _, _rest = key.partition(".")
        if not area or area in _SKIP_PREFIXES:
            continue
        level = "lesen" if key.endswith(_READ_SUFFIXES) else "bearbeiten"
        if levels.get(area) != "bearbeiten":
            levels[area] = level
    return [{"bereich": area, "stufe": level} for area, level in sorted(levels.items())]


def _mb(value: int | None) -> int | None:
    return None if value is None else int(round(value / (1024 * 1024)))


def collect(db: Session, user: CurrentUser, *, platform=None, access=None) -> dict[str, Any]:
    """Angaben zum eigenen Konto und zur Organisation (nur Codes, Bezeichnungen und Zahlen)."""
    from app.assistant import credits, history, settings_service
    from app.services import role_service

    tenant_id = user.current_tenant_id
    facts: dict[str, Any] = {}
    label = role_service.role_labels(db, tenant_id, [user.user_id], user.preferred_language).get(user.user_id)
    facts["rollen"] = [part.strip() for part in (label or "").split(",") if part.strip()]
    facts["rechte"] = rights_by_area(frozenset(user.permissions))
    facts["zweiter_faktor_aktiv"] = bool(user.mfa_verified)
    access = access if access is not None else settings_service.data_access(db, user, platform)
    row = settings_service.tenant_row(db, tenant_id)
    facts["assistent"] = {
        "datenfragen": access.reason is None,
        "datenbereiche": sorted(area for area in access.areas if area in settings_service.DATA_AREAS),
        "finanzzahlen": bool(access.finance),
        "vertrauliche_inhalte_mit_bestaetigung": bool(access.confidential),
        "verlauf_tage": history.retention_days(db, tenant_id),
        "import": bool(getattr(row, "import_enabled", False)) if row is not None else False,
    }
    numbers: dict[str, Any] = {}
    manage = user.can(P.SETTINGS_MANAGE)
    if manage:
        quota = credits.quota(db, tenant_id)
        numbers["kontingent_fragen_monat"] = quota
        numbers["kontingent_fragen_verbleibend"] = credits.available(db, tenant_id, quota)
        try:
            from app.services.tenant_service import TenantService

            subscription = TenantService().get_subscription(db, tenant_id, user)
        except Exception as exc:  # noqa: BLE001 - Abo ist eine Zusatzangabe; ohne sie bleibt der Rest
            _logger.warning("assistant: Abo nicht bestimmt (%s)", type(exc).__name__)
            subscription = None
        if subscription is not None:
            facts["abo"] = {"name": subscription.plan_name, "abrechnung": subscription.billing_cycle,
                            "funktionen": sorted(feature.code for feature in subscription.features or [])[:40]}
            numbers["speicher_belegt_mb"] = _mb(subscription.storage_used_bytes)
            limit = subscription.storage_quota_bytes
            if limit is None and subscription.included_storage_bytes is not None:
                limit = int(subscription.included_storage_bytes) + int(subscription.package_storage_bytes or 0)
            if limit is not None:
                numbers["speicher_limit_mb"] = _mb(limit)
            numbers["personen_mit_login"] = subscription.user_count
        from app.public_links import collect_all

        try:
            numbers["zugangslinks_aktiv"] = len(collect_all(db, tenant_id))
        except Exception as exc:  # noqa: BLE001 - Zusatzangabe
            _logger.warning("assistant: Zugangslinks nicht gezählt (%s)", type(exc).__name__)
    else:
        facts["nur_mit_einstellungen_verwalten"] = ["abo", "kontingent", "speicher", "zugangslinks"]
    facts["zahlen"] = numbers
    return facts
