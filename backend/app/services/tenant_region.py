"""Kanton/Region des Vereins prüfen (Einrichtung 1.11, E1).

Eigenes Modul, weil der Abgleich mit der OpenHolidays API die Verbindungs-Dienste
(``services/connections``) braucht: ``tenant_locale`` wird auch von Modellen und Workern
erreicht (Speicher-Worker), die diese Dienste und ihre Geheimnisse nicht laden dürfen
(``tests/test_process_kind_secrets.py``).
"""
from __future__ import annotations

import logging

from app.services.tenant_locale import REGION_RE, TenantLocaleError

_logger = logging.getLogger(__name__)


def normalize_region_code(value: str | None) -> str | None:
    """Leer = kein Kanton (NULL). Format ISO 3166-2, danach Abgleich mit der OpenHolidays API."""
    cleaned = (value or "").strip().upper()
    if not cleaned:
        return None
    if not REGION_RE.match(cleaned):
        raise TenantLocaleError("invalid_region")
    known = _known_regions(cleaned[:2])
    if known is not None and cleaned not in known:
        raise TenantLocaleError("invalid_region")
    return cleaned


def _known_regions(country: str) -> set[str] | None:
    """Regionen der ersten Ebene (Kantone) eines Landes oder ``None``, wenn die API nicht
    verfügbar ist (dann nur Formatprüfung). Ein unbekanntes Land ergibt eine leere Menge."""
    from app.services.cloud_import.http import ProviderError
    from app.services.connections import providers
    from app.services.connections import sync as base_sync
    from app.services.connections.holidays import api as holiday_api
    from app.services.connections.holidays import sync as holiday_sync
    from app.services.connections.providers.base import InvalidSourceData

    try:
        found = holiday_sync.provider()
    except base_sync.SyncFailure:
        return None
    client = providers.client_for(found)
    try:
        countries = {str(item.get("isoCode") or "").upper() for item in found.countries(client)}
        if country not in countries:
            return set()
        items = holiday_api.flatten_subdivisions(found.subdivisions(client, country), None, max_depth=1)
    except (ProviderError, InvalidSourceData):
        # Erwarteter Ausfall eines externen Dienstes: Formatprüfung genügt (Vorschlagswert)
        _logger.info("OpenHolidays nicht erreichbar, Kanton nur im Format geprüft")
        return None
    return {item["code"] for item in items if item["level"] == 1}
